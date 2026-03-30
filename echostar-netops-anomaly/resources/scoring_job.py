"""
PyDABs Job resource for anomaly scoring (every 15 min) and demand forecasting.

Task graph:
    score_anomalies        score_forecasts        (parallel)
          |                      |
    write_anomaly_scores   write_demand_forecast
          |
    evaluate_alert_condition
"""

from databricks.bundles.jobs import Job, NotebookTask, Task, TaskDependency

_CUSTOM_TAGS = {
    "project": "netops-anomaly-detection",
    "cost-center": "dish-wireless-ops",
}

score_anomalies = Task(
    task_key="score_anomalies",
    notebook_task=NotebookTask(
        notebook_path="src/scoring/score_anomalies.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "model_name": "${var.anomaly_model_name}",
            "model_alias": "champion",
            "score_window_minutes": "30",
        },
    ),
)

score_forecasts = Task(
    task_key="score_forecasts",
    notebook_task=NotebookTask(
        notebook_path="src/scoring/score_forecasts.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "model_name": "${var.forecast_model_name}",
            "model_alias": "champion",
            "forecast_horizon_hours": "24",
        },
    ),
)

evaluate_alert_condition = Task(
    task_key="evaluate_alert_condition",
    depends_on=[TaskDependency(task_key="score_anomalies")],
    notebook_task=NotebookTask(
        notebook_path="src/scoring/score_anomalies.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "action": "evaluate_alert",
            "anomaly_score_threshold": "${var.anomaly_score_threshold}",
        },
    ),
)

# TODO: update cron if scoring_interval_minutes changes from default 15
job = Job(
    name="echostar_netops_scoring",
    tags=_CUSTOM_TAGS,
    schedule={
        "quartz_cron_expression": "0 */15 * * * ?",
        "timezone_id": "UTC",
    },
    email_notifications={
        "on_failure": ["${var.notification_email}"],
    },
    parameters=[
        {"name": "catalog", "default": "${var.catalog}"},
        {"name": "schema", "default": "${var.schema}"},
    ],
    tasks=[
        score_anomalies,
        score_forecasts,
        evaluate_alert_condition,
    ],
)
