# Databricks notebook source

# COMMAND ----------

# MAGIC %md
# MAGIC # Register Genie Space as a Unity Catalog Function
# MAGIC
# MAGIC This notebook registers a Python function in Unity Catalog that wraps
# MAGIC a Genie Space as a callable AI tool. Once registered, the function can be:
# MAGIC   - Called from SQL: `SELECT <catalog>.<schema>.ask_genie('your question')`
# MAGIC   - Used as a tool by any UC-tool-enabled Databricks agent
# MAGIC   - Invoked from the MATEO pipeline for the IHS IQ Capacity Chatbot
# MAGIC
# MAGIC The function creates a new Genie conversation for each call (stateless).
# MAGIC For stateful multi-user tracking, see `genie_stateful_agent.py`.
# MAGIC
# MAGIC ## Known limitation
# MAGIC
# MAGIC UC Python functions run in a sandboxed environment that cannot import
# MAGIC external packages. The function body uses only stdlib + `requests`
# MAGIC (pre-installed) + `dbutils.secrets` for credential access.

# COMMAND ----------

import re

from databricks.sdk import WorkspaceClient

# COMMAND ----------

# MAGIC %md
# MAGIC ## Parameters

# COMMAND ----------

_ID_RE = re.compile(r"^[a-zA-Z0-9_]+$")


def _validate_id(name, kind="identifier"):
    if not name or len(name) > 255 or not _ID_RE.match(name):
        raise ValueError(f"{kind} is empty or contains invalid characters: {name!r}")
    return name


space_id = dbutils.widgets.get("space_id")  # noqa: F821
uc_catalog = _validate_id(dbutils.widgets.get("uc_catalog"), "catalog")  # noqa: F821
uc_schema = _validate_id(dbutils.widgets.get("uc_schema"), "schema")  # noqa: F821
function_name = dbutils.widgets.get("function_name")  # noqa: F821
secret_scope = dbutils.widgets.get("secret_scope") if dbutils.widgets.get("secret_scope") else "git"  # noqa: F821
secret_key = dbutils.widgets.get("secret_key") if dbutils.widgets.get("secret_key") else "api_token"  # noqa: F821

if not function_name:
    function_name = "ask_genie"

function_name = _validate_id(function_name, "function_name")

w = WorkspaceClient()

print(f"Registering UC function: {uc_catalog}.{uc_schema}.{function_name}")
print(f"Genie space: {space_id}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Ensure Schema Exists

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {uc_catalog}.{uc_schema}")  # noqa: F821

# COMMAND ----------

# MAGIC %md
# MAGIC ## Register the UC Function
# MAGIC
# MAGIC The function body is a raw Python string embedded in SQL. This is the
# MAGIC only way to pass a Genie space ID through a UC function without hardcoding
# MAGIC credentials. The API token is read from secrets at function call time so it
# MAGIC is never embedded in the UC catalog.
# MAGIC
# MAGIC The function creates a new conversation for each call (stateless). It:
# MAGIC 1. Starts a conversation via `POST /start-conversation`
# MAGIC 2. Polls until Genie finishes (COMPLETED, EXECUTING_QUERY, FAILED, CANCELED)
# MAGIC 3. Extracts the SQL result or text answer from attachments
# MAGIC 4. Returns the result as a string

# COMMAND ----------

create_fn_sql = f"""
CREATE OR REPLACE FUNCTION {uc_catalog}.{uc_schema}.{function_name}(question STRING)
RETURNS STRING
LANGUAGE PYTHON
COMMENT 'Ask a natural language question to the DISH Media Genie space.
         Genie translates the question into SQL, executes it, and returns a
         plain-English answer plus the generated SQL.
         Use for: cost lookups, usage trends, ad ops analysis.
         Limitations: single-conversation context (no per-user isolation).
         For multi-user use cases, use the stateful agent pattern.'
AS $$
    import json
    import time
    import requests

    WORKSPACE_HOST   = spark.conf.get("spark.databricks.workspaceUrl")
    API_TOKEN        = dbutils.secrets.get("{secret_scope}", "{secret_key}")
    SPACE_ID         = "{space_id}"
    BASE_URL         = f"https://{{WORKSPACE_HOST}}/api/2.0/genie/spaces/{{SPACE_ID}}"

    headers = {{
        "Authorization": f"Bearer {{API_TOKEN}}",
        "Content-Type":  "application/json",
    }}

    # Start a new conversation for each call (stateless)
    start_resp = requests.post(
        f"{{BASE_URL}}/start-conversation",
        headers=headers,
        json={{"content": question}},
        timeout=30,
    )
    start_resp.raise_for_status()
    data            = start_resp.json()
    conversation_id = data["conversation_id"]
    message_id      = data["message_id"]

    # Poll until Genie finishes generating the answer (max 120 seconds)
    poll_url = f"{{BASE_URL}}/conversations/{{conversation_id}}/messages/{{message_id}}"
    backoff = 2
    deadline = time.time() + 120

    while time.time() < deadline:
        poll_resp = requests.get(poll_url, headers=headers, timeout=30)
        poll_resp.raise_for_status()
        msg = poll_resp.json()
        status = msg.get("status", "")

        if status == "COMPLETED":
            for att in msg.get("attachments", []):
                if "text" in att:
                    return att["text"]["content"]
            return "Genie returned no text answer."

        if status == "EXECUTING_QUERY":
            qr_url = f"{{poll_url}}/query-result"
            qr_resp = requests.get(qr_url, headers=headers, timeout=30)
            if qr_resp.ok:
                qr = qr_resp.json()
                try:
                    cols = [c["name"] for c in
                            qr["statement_response"]["manifest"]["schema"]["columns"]]
                    rows = qr["statement_response"]["result"].get("data_array", [])
                    return json.dumps({{"columns": cols, "rows": rows[:20]}})
                except (KeyError, TypeError):
                    pass
            return "Genie executed a query but the result could not be parsed."

        if status in ("FAILED", "CANCELED"):
            return f"Genie query ended with status: {{status}}"

        time.sleep(min(backoff, 10))
        backoff *= 1.5

    return "Genie timed out after 120 seconds."
$$
"""

spark.sql(create_fn_sql)  # noqa: F821
print(f"Function created: {uc_catalog}.{uc_schema}.{function_name}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Smoke Test

# COMMAND ----------

result = spark.sql(  # noqa: F821
    f"SELECT {uc_catalog}.{uc_schema}.{function_name}('What were the top 5 campaigns by spend?') AS answer"
)
result.show(truncate=False)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Grant EXECUTE to Consumers

# COMMAND ----------

spark.sql(f"GRANT EXECUTE ON FUNCTION {uc_catalog}.{uc_schema}.{function_name} TO `data-consumers`")  # noqa: F821
print("EXECUTE granted to data-consumers")
