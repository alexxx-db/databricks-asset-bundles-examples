"""
PyDABs Job resource for weekly model training, validation, and promotion.

Task graph:
    extract_training_features
             |
        ┌────┴────┐
    train_anomaly  train_forecast   (parallel)
        |               |
        └────┬────┘
       validate_models
             |
       promote_champions  (run_if: ALL_SUCCESS)
             |
      setup_monitoring    (post-promotion: refresh monitors)
"""

from databricks.bundles.jobs import Job, NotebookTask, Task, TaskDependency

_CUSTOM_TAGS = {
    "project": "netops-anomaly-detection",
    "cost-center": "dish-wireless-ops",
}

_ENVIRONMENT = {
    "environment_key": "default",
    "spec": {
        "environment_version": "4",
        "dependencies": ["dist/*.whl"],
    },
}

extract_training_features = Task(
    task_key="extract_training_features",
    notebook_task=NotebookTask(
        notebook_path="src/features/feature_engineering.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "lookback_days": "90",
        },
    ),
)

train_anomaly_model = Task(
    task_key="train_anomaly_model",
    depends_on=[TaskDependency(task_key="extract_training_features")],
    notebook_task=NotebookTask(
        notebook_path="src/training/train_anomaly_model.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "experiment_name": "${var.experiment_name}",
            "model_name": "${var.anomaly_model_name}",
        },
    ),
)

train_forecast_model = Task(
    task_key="train_forecast_model",
    depends_on=[TaskDependency(task_key="extract_training_features")],
    notebook_task=NotebookTask(
        notebook_path="src/training/train_forecast_model.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "experiment_name": "${var.experiment_name}",
            "model_name": "${var.forecast_model_name}",
        },
    ),
)

validate_models = Task(
    task_key="validate_models",
    depends_on=[
        TaskDependency(task_key="train_anomaly_model"),
        TaskDependency(task_key="train_forecast_model"),
    ],
    notebook_task=NotebookTask(
        notebook_path="src/training/validate_models.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "anomaly_model_name": "${var.anomaly_model_name}",
            "forecast_model_name": "${var.forecast_model_name}",
            "experiment_name": "${var.experiment_name}",
        },
    ),
)

promote_champions = Task(
    task_key="promote_champions",
    depends_on=[TaskDependency(task_key="validate_models")],
    run_if="ALL_SUCCESS",
    notebook_task=NotebookTask(
        notebook_path="src/training/validate_models.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "anomaly_model_name": "${var.anomaly_model_name}",
            "forecast_model_name": "${var.forecast_model_name}",
            "action": "promote",
        },
    ),
)

setup_monitoring = Task(
    task_key="setup_monitoring",
    depends_on=[TaskDependency(task_key="promote_champions")],
    notebook_task=NotebookTask(
        notebook_path="src/monitoring/setup_lakehouse_monitoring.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "slicing_exprs": "${var.monitor_slicing_exprs}",
        },
    ),
)

job = Job(
    name="echostar_netops_model_training",
    tags=_CUSTOM_TAGS,
    schedule={
        "quartz_cron_expression": "${var.retraining_cron}",
        "timezone_id": "UTC",
    },
    email_notifications={
        "on_failure": ["${var.notification_email}"],
    },
    parameters=[
        {"name": "catalog", "default": "${var.catalog}"},
        {"name": "schema", "default": "${var.schema}"},
        {"name": "experiment_name", "default": "${var.experiment_name}"},
        {"name": "anomaly_model_name", "default": "${var.anomaly_model_name}"},
        {"name": "forecast_model_name", "default": "${var.forecast_model_name}"},
    ],
    tasks=[
        extract_training_features,
        train_anomaly_model,
        train_forecast_model,
        validate_models,
        promote_champions,
        setup_monitoring,
    ],
)
