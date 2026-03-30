"""
Bundle mutators: cross-cutting concerns applied after resource generation.

Why mutators:
    Mutators run AFTER load_resources() has generated all 19 BU job triplets.
    They are applied to every job in the bundle graph. This is the correct place
    for concerns that span all BUs uniformly — email notifications, governance
    quality gates, environment pinning — because they cannot be expressed cleanly
    inside the per-BU generator functions without coupling them to deployment
    policy.

    Two mutators are registered:
      apply_governance_gate   -- adds a data-quality check task before deploy
                                 for BUs with governance_score < 3
      apply_notification_policy -- adds on_failure email notifications for
                                   non-dev targets only

    The @job_mutator decorator is provided by databricks-bundles. It receives
    each Job object after the bundle graph is resolved and returns a (potentially
    modified) Job. The function is called once per job in the bundle.
"""

from dataclasses import replace

from databricks.bundles.core import Bundle, job_mutator
from databricks.bundles.jobs import Job, JobEmailNotifications, Task


@job_mutator
def apply_notification_policy(bundle: Bundle, job: Job) -> Job:
    """
    Add on_failure email notifications for non-dev targets.

    Why conditional on target:
        Dev deploys run frequently (every PR) and generate noise if they
        send failure emails. Prod and staging runs are infrequent and
        represent real governance events — failures must be surfaced.
    """
    if bundle.target == "dev":
        return job

    notifications = JobEmailNotifications.from_dict(
        {
            "on_failure": ["${workspace.current_user.userName}"],
            "no_alert_for_skipped_runs": True,
        }
    )
    return replace(job, email_notifications=notifications)


@job_mutator
def apply_governance_gate(bundle: Bundle, job: Job) -> Job:
    """
    For deploy jobs targeting low-governance-maturity BUs (score < 3),
    prepend a governance readiness check task that verifies:
      1. The UC schema exists and is accessible
      2. Required tags (pii_classification, data_domain) are defined in UC
      3. At least one table exists in the schema (data has landed)

    This gate prevents Genie deploy from creating an empty space that will
    confuse end users and generate support load.

    Detection: we identify deploy jobs by the presence of "deploy" in the
    job name. Only deploy jobs get the governance gate — sync and permissions
    jobs are unaffected.

    Note: BU governance scores are embedded in job tags at generation time
    by _make_deploy_job(). Read them from job.tags to decide whether to gate.
    """
    if "deploy" not in (job.name or ""):
        return job

    score_str = (job.tags or {}).get("governance_score", "5")
    try:
        score = int(score_str)
    except ValueError:
        score = 5

    if score >= 3:
        return job

    # Prepend a governance readiness check task.
    check_task = Task.from_dict(
        {
            "task_key": "governance_readiness_check",
            "notebook_task": {
                "notebook_path": "./src/governance_readiness_check.py",
                "base_parameters": {
                    "uc_catalog": "${var.uc_catalog}",
                    "uc_schema": "{{job.parameters.uc_schema}}",
                },
            },
        }
    )

    existing_tasks = []
    for t in job.tasks or []:
        t_dict = t.as_dict() if hasattr(t, "as_dict") else t
        t_dict.setdefault("depends_on", []).append({"task_key": "governance_readiness_check"})
        existing_tasks.append(Task.from_dict(t_dict))

    return replace(job, tasks=[check_task] + existing_tasks)
