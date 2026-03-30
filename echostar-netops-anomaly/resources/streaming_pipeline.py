"""
PyDABs Pipeline resource for the continuous telemetry ingestion pipeline.

DESIGN NOTE — Why continuous: True
    Network telemetry arrives from distributed OSS probes at sub-minute
    frequency. Anomaly detection is only actionable if scoring latency is
    low (< 5 minutes from event to scored). A triggered pipeline would
    introduce batch scheduling lag (minimum ~1 minute per trigger cycle plus
    scheduling overhead), while continuous mode keeps the pipeline running
    with micro-batch intervals of 30 seconds, achieving near-real-time
    freshness in the silver and gold tables.

    The scoring job reads from the Delta output tables via a separate
    scheduled job (every 15 minutes). This decouples ingestion latency
    (seconds) from scoring latency (minutes), allowing independent scaling.
"""

from databricks.bundles.pipelines import Pipeline

pipeline = Pipeline.from_dict(
    {
        "name": "echostar_netops_telemetry_pipeline",
        "continuous": True,
        "channel": "CURRENT",
        "serverless": True,
        "catalog": "${var.catalog}",
        "schema": "${var.schema}",
        "libraries": [
            {"file": {"path": "../src/ingestion/bronze_telemetry.py"}},
            {"file": {"path": "../src/ingestion/silver_telemetry.py"}},
            {"file": {"path": "../src/ingestion/gold_features.py"}},
        ],
        "configuration": {
            "kafka_bootstrap_servers": "${var.kafka_bootstrap_servers}",
            "kafka_telemetry_topic": "${var.kafka_telemetry_topic}",
            "kafka_consumer_group": "${var.kafka_consumer_group}",
            "telemetry_s3_fallback_path": "${var.telemetry_s3_fallback_path}",
            "spark.databricks.delta.schema.autoMerge.enabled": "true",
            "pipelines.trigger.interval": "30 seconds",
        },
        "clusters": [],
    }
)
