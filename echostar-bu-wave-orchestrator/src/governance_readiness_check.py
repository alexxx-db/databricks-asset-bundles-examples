# Databricks notebook source

# COMMAND ----------

# MAGIC %md
# MAGIC # Governance Readiness Check
# MAGIC
# MAGIC Pre-deploy quality gate for BUs with low governance maturity (score < 3).
# MAGIC Verifies that the target UC schema is ready for Genie Space deployment:
# MAGIC
# MAGIC 1. **Schema exists** — the UC schema must be accessible.
# MAGIC 2. **Required tags defined** — `pii_classification` and `data_domain` tags
# MAGIC    must exist in the UC tag system for this schema.
# MAGIC 3. **Data has landed** — at least one table must exist in the schema.
# MAGIC
# MAGIC If any check fails, the notebook exits with `GOVERNANCE_NOT_READY`,
# MAGIC which triggers a non-zero exit and blocks the downstream deploy task.

# COMMAND ----------

uc_catalog = dbutils.widgets.get("uc_catalog")  # noqa: F821
uc_schema = dbutils.widgets.get("uc_schema")  # noqa: F821

print(f"Governance readiness check for: {uc_catalog}.{uc_schema}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Check 1: Schema Exists

# COMMAND ----------

import re

_ID_RE = re.compile(r"^[a-zA-Z0-9_]+$")


def _validate_id(name, kind="identifier"):
    if not name or len(name) > 255 or not _ID_RE.match(name):
        raise ValueError(f"{kind} is empty or contains invalid characters: {name!r}")
    return name


catalog = _validate_id(uc_catalog, "catalog")
schema = _validate_id(uc_schema, "schema")

schema_ok = False
try:
    spark.sql(f"DESCRIBE SCHEMA {catalog}.{schema}")  # noqa: F821
    schema_ok = True
    print(f"  [PASS] Schema {catalog}.{schema} exists and is accessible.")
except Exception as e:
    print(f"  [FAIL] Schema {catalog}.{schema} not accessible: {e}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Check 2: Required Tags Defined
# MAGIC
# MAGIC Unity Catalog tags are checked via `system.information_schema.column_tags`.
# MAGIC We verify that at least one column in the schema has `pii_classification`
# MAGIC and `data_domain` tags defined.

# COMMAND ----------

REQUIRED_TAGS = ["pii_classification", "data_domain"]
tags_ok = True

for tag_name in REQUIRED_TAGS:
    try:
        result = spark.sql(  # noqa: F821
            f"""
            SELECT COUNT(*) AS cnt
            FROM {catalog}.information_schema.column_tags
            WHERE schema_name = '{schema}'
              AND tag_name = '{tag_name}'
            """
        )
        count = result.collect()[0]["cnt"]
        if count > 0:
            print(f"  [PASS] Tag '{tag_name}' found ({count} columns tagged).")
        else:
            print(f"  [FAIL] Tag '{tag_name}' not found on any column in {catalog}.{schema}.")
            tags_ok = False
    except Exception as e:
        print(f"  [FAIL] Could not check tag '{tag_name}': {e}")
        tags_ok = False

# COMMAND ----------

# MAGIC %md
# MAGIC ## Check 3: At Least One Table Exists

# COMMAND ----------

tables_ok = False
try:
    tables = spark.sql(f"SHOW TABLES IN {catalog}.{schema}")  # noqa: F821
    table_count = tables.count()
    if table_count > 0:
        tables_ok = True
        print(f"  [PASS] {table_count} table(s) found in {catalog}.{schema}.")
    else:
        print(f"  [FAIL] No tables found in {catalog}.{schema}. Data has not landed.")
except Exception as e:
    print(f"  [FAIL] Could not list tables: {e}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Readiness Report

# COMMAND ----------

print("\n" + "=" * 60)
print("Governance Readiness Report")
print(f"  Catalog: {catalog}")
print(f"  Schema:  {schema}")
print(f"  Schema exists:    {'PASS' if schema_ok else 'FAIL'}")
print(f"  Required tags:    {'PASS' if tags_ok else 'FAIL'}")
print(f"  Tables present:   {'PASS' if tables_ok else 'FAIL'}")
print("=" * 60)

if not all([schema_ok, tags_ok, tables_ok]):
    print("\nGOVERNANCE NOT READY — blocking deploy.")
    dbutils.notebook.exit("GOVERNANCE_NOT_READY")  # noqa: F821
else:
    print("\nAll checks passed — deploy may proceed.")
