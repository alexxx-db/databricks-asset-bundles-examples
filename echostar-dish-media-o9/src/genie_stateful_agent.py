# Databricks notebook source

# COMMAND ----------

# MAGIC %md
# MAGIC # Stateful Multi-User Genie Conversation Manager
# MAGIC
# MAGIC Maintains per-user Genie conversation state in a Delta table.
# MAGIC Each `(user_email, session_id)` pair gets its own Genie conversation ID.
# MAGIC Messages within a session are sent to the same conversation, giving
# MAGIC Genie the context of prior questions in the session.
# MAGIC
# MAGIC ## State table schema
# MAGIC
# MAGIC | Column | Type | Description |
# MAGIC |--------|------|-------------|
# MAGIC | `user_email` | STRING | Account manager identity |
# MAGIC | `session_id` | STRING | Workflow session (e.g. UUID from O9 request) |
# MAGIC | `conversation_id` | STRING | Genie conversation ID |
# MAGIC | `created_at` | TIMESTAMP | When the conversation was first created |
# MAGIC | `last_used_at` | TIMESTAMP | When the conversation was last used |
# MAGIC
# MAGIC ## Why Delta
# MAGIC
# MAGIC Conversations can span multiple Databricks job runs (async approval
# MAGIC workflow). In-memory storage would lose state between runs. Delta
# MAGIC provides ACID semantics so concurrent account managers don't clobber
# MAGIC each other's session records.

# COMMAND ----------

import json
import re
import time
from datetime import datetime, timezone

import requests
from databricks.sdk import WorkspaceClient

# COMMAND ----------

# MAGIC %md
# MAGIC ## Parameters

# COMMAND ----------

space_id = dbutils.widgets.get("space_id")  # noqa: F821
uc_catalog = dbutils.widgets.get("uc_catalog")  # noqa: F821
uc_schema = dbutils.widgets.get("uc_schema")  # noqa: F821
state_table = dbutils.widgets.get("state_table") if dbutils.widgets.get("state_table") else "genie_conversation_state"  # noqa: F821

_ID_RE = re.compile(r"^[a-zA-Z0-9_]+$")


def _validate_id(name, kind="identifier"):
    if not name or len(name) > 255 or not _ID_RE.match(name):
        raise ValueError(f"{kind} is empty or contains invalid characters: {name!r}")
    return name


catalog = _validate_id(uc_catalog, "catalog")
schema = _validate_id(uc_schema, "schema")
table_name = _validate_id(state_table, "state_table")
fqn = f"{catalog}.{schema}.{table_name}"

print(f"Space ID:    {space_id}")
print(f"State table: {fqn}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Ensure State Table Exists
# MAGIC
# MAGIC Creates the Delta state table if it doesn't exist. Change Data Feed is
# MAGIC enabled for auditability — you can track when conversations were created,
# MAGIC reused, or expired.

# COMMAND ----------


def ensure_state_table(fqn: str) -> None:
    """Create the Delta state table if it doesn't exist."""
    spark.sql(  # noqa: F821
        f"""
        CREATE TABLE IF NOT EXISTS {fqn} (
            user_email      STRING      NOT NULL,
            session_id      STRING      NOT NULL,
            conversation_id STRING      NOT NULL,
            created_at      TIMESTAMP   NOT NULL,
            last_used_at    TIMESTAMP   NOT NULL
        )
        USING DELTA
        TBLPROPERTIES ('delta.enableChangeDataFeed' = 'true')
        """
    )
    print(f"State table ready: {fqn}")


ensure_state_table(fqn)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Genie API Helpers
# MAGIC
# MAGIC Low-level functions for starting conversations, sending follow-up messages,
# MAGIC and polling for completion. Uses the REST API directly (same pattern as
# MAGIC the UC function tool) because the Databricks SDK's Genie client doesn't
# MAGIC expose conversation-level message methods.

# COMMAND ----------

w = WorkspaceClient()
workspace_host = w.config.host.rstrip("/")

CONVERSATION_TTL_HOURS = 4


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {w.config.token}",
        "Content-Type": "application/json",
    }


def _base_url() -> str:
    return f"{workspace_host}/api/2.0/genie/spaces/{space_id}"


def _start_conversation(question: str) -> dict:
    """Start a new Genie conversation."""
    r = requests.post(
        f"{_base_url()}/start-conversation",
        headers=_headers(),
        json={"content": question},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _follow_up(conversation_id: str, question: str) -> dict:
    """Send a follow-up message to an existing conversation."""
    r = requests.post(
        f"{_base_url()}/conversations/{conversation_id}/messages",
        headers=_headers(),
        json={"content": question},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _poll(conversation_id: str, message_id: str, timeout_s: int = 120) -> dict:
    """Poll until the message reaches a terminal state."""
    url = f"{_base_url()}/conversations/{conversation_id}/messages/{message_id}"
    backoff = 2
    deadline = time.time() + timeout_s

    while time.time() < deadline:
        r = requests.get(url, headers=_headers(), timeout=30)
        r.raise_for_status()
        data = r.json()
        status = data.get("status", "")
        if status in ("COMPLETED", "EXECUTING_QUERY", "FAILED", "CANCELED"):
            return data
        time.sleep(min(backoff, 10))
        backoff *= 1.5

    raise TimeoutError("Genie did not respond in time")


def _extract_answer(msg: dict, conversation_id: str, message_id: str) -> str:
    """Extract the answer from a completed Genie message."""
    status = msg.get("status", "")

    for att in msg.get("attachments", []):
        if "text" in att:
            return att["text"]["content"]

    if status == "EXECUTING_QUERY":
        qr_url = f"{_base_url()}/conversations/{conversation_id}/messages/{message_id}/query-result"
        r = requests.get(qr_url, headers=_headers(), timeout=30)
        if r.ok:
            qr = r.json()
            try:
                sr = qr["statement_response"]
                cols = [c["name"] for c in sr["manifest"]["schema"]["columns"]]
                rows = sr["result"].get("data_array", [])
                sql = next(
                    (a["query"]["query"] for a in msg.get("attachments", []) if "query" in a),
                    "",
                )
                return json.dumps({"columns": cols, "rows": rows[:50], "sql": sql})
            except (KeyError, TypeError):
                pass

    return f"Genie status={status}, no parseable answer."


# COMMAND ----------

# MAGIC %md
# MAGIC ## Session Management
# MAGIC
# MAGIC `get_or_create_conversation` resolves an existing conversation for the
# MAGIC `(user_email, session_id)` pair, or creates a new one if none exists or
# MAGIC the existing one has expired (> 4 hours old).
# MAGIC
# MAGIC `ask_in_session` is the main entry point: it resolves the conversation,
# MAGIC sends the question (as a new conversation or follow-up), polls for the
# MAGIC result, and updates the state table.

# COMMAND ----------


def get_or_create_conversation(user_email: str, session_id: str, question: str) -> tuple[str, str, bool]:
    """
    Resolve or create a Genie conversation for this user+session.

    Returns: (conversation_id, message_id, is_new_conversation)
    """
    now = datetime.now(timezone.utc)

    # Check for existing non-expired conversation
    existing = spark.sql(  # noqa: F821
        f"""
        SELECT conversation_id, last_used_at
        FROM {fqn}
        WHERE user_email = '{user_email}'
          AND session_id = '{session_id}'
        ORDER BY last_used_at DESC
        LIMIT 1
        """
    ).collect()

    if existing:
        row = existing[0]
        last_used = row["last_used_at"]
        age_hours = (now - last_used.replace(tzinfo=timezone.utc)).total_seconds() / 3600

        if age_hours < CONVERSATION_TTL_HOURS:
            # Reuse existing conversation — send as follow-up
            conversation_id = row["conversation_id"]
            resp = _follow_up(conversation_id, question)
            message_id = resp.get("message_id") or resp.get("id")

            # Update last_used_at
            spark.sql(  # noqa: F821
                f"""
                UPDATE {fqn}
                SET last_used_at = current_timestamp()
                WHERE user_email = '{user_email}'
                  AND session_id = '{session_id}'
                  AND conversation_id = '{conversation_id}'
                """
            )
            print(f"[Genie] Reusing conversation {conversation_id} for {user_email}")
            return conversation_id, message_id, False

    # Create new conversation
    resp = _start_conversation(question)
    conversation_id = resp["conversation_id"]
    message_id = resp["message_id"]

    # MERGE into state table (upsert)
    spark.sql(  # noqa: F821
        f"""
        MERGE INTO {fqn} AS target
        USING (SELECT
            '{user_email}' AS user_email,
            '{session_id}' AS session_id,
            '{conversation_id}' AS conversation_id,
            current_timestamp() AS created_at,
            current_timestamp() AS last_used_at
        ) AS source
        ON target.user_email = source.user_email AND target.session_id = source.session_id
        WHEN MATCHED THEN UPDATE SET
            conversation_id = source.conversation_id,
            created_at = source.created_at,
            last_used_at = source.last_used_at
        WHEN NOT MATCHED THEN INSERT *
        """
    )
    print(f"[Genie] New conversation {conversation_id} for {user_email}")
    return conversation_id, message_id, True


def ask_in_session(
    question: str,
    user_email: str,
    session_id: str,
) -> str:
    """
    Ask a question in a per-user stateful Genie session.

    Resolves or creates a conversation for (user_email, session_id),
    sends the question, polls for the result, and returns the answer.
    """
    conversation_id, message_id, is_new = get_or_create_conversation(user_email, session_id, question)
    msg = _poll(conversation_id, message_id)
    return _extract_answer(msg, conversation_id, message_id)


# COMMAND ----------

# MAGIC %md
# MAGIC ## Demo: Two Concurrent Account Managers
# MAGIC
# MAGIC Simulates two independent workflow sessions. Each account manager gets
# MAGIC their own Genie conversation context. Adam's follow-up question ("Break
# MAGIC that down by network") refers to his prior question, not the other
# MAGIC manager's.

# COMMAND ----------

# Simulate Adam's workflow session
print("=" * 70)
print("ADAM's session")
print("=" * 70)

result_adam_1 = ask_in_session(
    question="What's the CPM for DISH+ Q2?",
    user_email="adam.furman@dish.com",
    session_id="session-abc-123",
)
print(f"Q: What's the CPM for DISH+ Q2?\nA: {result_adam_1[:500]}")

result_adam_2 = ask_in_session(
    question="Break that down by network.",
    user_email="adam.furman@dish.com",
    session_id="session-abc-123",
)
print(f"\nQ: Break that down by network.\nA: {result_adam_2[:500]}")

# COMMAND ----------

# Simulate separate account manager — gets own conversation context
print("\n" + "=" * 70)
print("OTHER MANAGER's session (independent context)")
print("=" * 70)

result_other = ask_in_session(
    question="What's the CPM for DISH+ Q2?",
    user_email="other.manager@dish.com",
    session_id="session-xyz-789",
)
print(f"Q: What's the CPM for DISH+ Q2?\nA: {result_other[:500]}")

# COMMAND ----------

# Verify per-user isolation in the state table
print("\n--- State table contents ---")
spark.sql(f"SELECT * FROM {fqn} ORDER BY user_email").show(truncate=False)  # noqa: F821
