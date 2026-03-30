"""
PyDABs Job resource for post-deploy initialization.

Run once after `databricks bundle deploy` to initialize the UC schema,
create Delta tables with explicit schemas, and set up Lakehouse Monitors.
This job is NOT scheduled — invoke via `databricks bundle run post_deploy_job`.
"""

from databricks.bundles.jobs import Job, NotebookTask, Task, TaskDependency

init_schema = Task(
    task_key="init_schema",
    notebook_task=NotebookTask(
        notebook_path="src/monitoring/setup_lakehouse_monitoring.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "action": "init_schema",
        },
    ),
)

setup_monitors = Task(
    task_key="setup_monitors",
    depends_on=[TaskDependency(task_key="init_schema")],
    notebook_task=NotebookTask(
        notebook_path="src/monitoring/setup_lakehouse_monitoring.py",
        base_parameters={
            "catalog": "${var.catalog}",
            "schema": "${var.schema}",
            "slicing_exprs": "${var.monitor_slicing_exprs}",
            "action": "setup_monitors",
        },
    ),
)

job = Job(
    name="echostar_netops_post_deploy",
    tags={
        "project": "netops-anomaly-detection",
        "cost-center": "dish-wireless-ops",
    },
    parameters=[
        {"name": "catalog", "default": "${var.catalog}"},
        {"name": "schema", "default": "${var.schema}"},
    ],
    tasks=[init_schema, setup_monitors],
)
