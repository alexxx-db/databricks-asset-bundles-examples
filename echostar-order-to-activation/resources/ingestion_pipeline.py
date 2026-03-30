"""
PyDABs Pipeline resource for order ingestion.

Defines the Lakeflow Declarative Pipeline that processes raw order events
through bronze → silver → gold layers. Runs serverless with schema auto-merge
enabled to handle evolving order JSON schemas.
"""

from databricks.bundles.pipelines import Pipeline

pipeline = Pipeline.from_dict(
    {
        "name": "echostar_order_ingestion",
        "serverless": True,
        "catalog": "${var.catalog}",
        "schema": "${var.schema}",
        "continuous": False,
        "channel": "CURRENT",
        "libraries": [
            {"file": {"path": "../src/ingestion/bronze_orders.py"}},
            {"file": {"path": "../src/ingestion/silver_orders.py"}},
            {"file": {"path": "../src/ingestion/gold_sla_metrics.py"}},
        ],
        "configuration": {
            "spark.databricks.delta.schema.autoMerge.enabled": "true",
            "s3_orders_path": "${var.s3_orders_path}",
            "sla_target_hours": "${var.sla_target_hours}",
        },
        "clusters": [],
    }
)
