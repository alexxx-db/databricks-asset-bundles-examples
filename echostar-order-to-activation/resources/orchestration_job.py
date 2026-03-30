"""
PyDABs Job resource for the order-to-activation orchestration workflow.

Task graph:

    ingest_orders  (pipeline_task → ingestion_pipeline)
          │
    order_quality_check  (notebook_task, emits bad_records task value)
          │
    branch_on_quality  (condition_task: bad_records > 0)
          │
    ┌─────┴──────┐
    │            │
    quarantine   trigger_provisioning  (outcome=false → no bad records)
    (outcome=true)        │
                   activation_monitor
                          │
                   refresh_sla_dashboard

Conditional routing uses ConditionTask with task value comparison.
The quarantine path fires when bad_records > 0; the provisioning path
fires when bad_records == 0 (outcome "false" from the > 0 condition).
"""

from databricks.bundles.jobs import (
    ConditionTask,
    ConditionTaskOp,
    Job,
    NotebookTask,
    PipelineTask,
    Task,
    TaskDependency,
)

# --- Task definitions ---

ingest_orders = Task(
    task_key="ingest_orders",
    pipeline_task=PipelineTask(
        pipeline_id="${resources.pipelines.ingestion_pipeline.id}",
    ),
)

order_quality_check = Task(
    task_key="order_quality_check",
    depends_on=[TaskDependency(task_key="ingest_orders")],
    notebook_task=NotebookTask(
        notebook_path="src/validation/order_quality_check.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
        },
    ),
)

# Condition task: evaluate whether bad_records > 0.
# Uses the task value set by order_quality_check via dbutils.jobs.taskValues.set().
# Template syntax {{tasks.<task_key>.values.<key>}} resolves at runtime.
branch_on_quality = Task(
    task_key="branch_on_quality",
    depends_on=[TaskDependency(task_key="order_quality_check")],
    condition_task=ConditionTask(
        left="{{tasks.order_quality_check.values.bad_records}}",
        op=ConditionTaskOp.GREATER_THAN,
        right="0",
    ),
)

# Quarantine path: fires when bad_records > 0 (condition outcome = "true").
quarantine_bad_orders = Task(
    task_key="quarantine_bad_orders",
    depends_on=[TaskDependency(task_key="branch_on_quality", outcome="true")],
    notebook_task=NotebookTask(
        notebook_path="src/remediation/quarantine_bad_orders.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
        },
    ),
)

# Provisioning path: fires when bad_records == 0 (condition outcome = "false").
trigger_provisioning = Task(
    task_key="trigger_provisioning",
    depends_on=[TaskDependency(task_key="branch_on_quality", outcome="false")],
    notebook_task=NotebookTask(
        notebook_path="src/provisioning/trigger_provisioning.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
        },
    ),
)

activation_monitor = Task(
    task_key="activation_monitor",
    depends_on=[TaskDependency(task_key="trigger_provisioning")],
    notebook_task=NotebookTask(
        notebook_path="src/assurance/activation_monitor.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "sla_target_hours": "${var.sla_target_hours}",
        },
    ),
)

refresh_sla_dashboard = Task(
    task_key="refresh_sla_dashboard",
    depends_on=[TaskDependency(task_key="activation_monitor")],
    dashboard_task={
        "dashboard_id": "${resources.dashboards.order_activation_sla_dashboard.id}",
        "warehouse_id": "${var.warehouse_id}",
    },
)

# --- Job definition ---

job = Job(
    name="echostar_order_to_activation",
    tags={
        "project": "order-to-activation",
        "team": "professional-services",
        "cost-center": "dish-home-services",
    },
    schedule={
        "quartz_cron_expression": "0 0 * * * ?",
        "timezone_id": "America/Denver",
    },
    email_notifications={
        "on_failure": ["${var.notification_email}"],
    },
    parameters=[
        {"name": "catalog", "default": "${var.catalog}"},
        {"name": "schema", "default": "${var.schema}"},
        {"name": "sla_target_hours", "default": "${var.sla_target_hours}"},
        {"name": "warehouse_id", "default": "${var.warehouse_id}"},
    ],
    tasks=[
        ingest_orders,
        order_quality_check,
        branch_on_quality,
        quarantine_bad_orders,
        trigger_provisioning,
        activation_monitor,
        refresh_sla_dashboard,
    ],
)
