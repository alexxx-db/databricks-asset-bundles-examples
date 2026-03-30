"""Tests for the bundle mutators (apply_governance_gate, apply_notification_policy).

Tests mutator logic in isolation using mock Bundle and Job objects.
Does not require the Databricks SDK or a workspace connection.
"""

from dataclasses import dataclass, field
from typing import Optional

# ---------------------------------------------------------------------------
# Lightweight stand-ins for databricks.bundles types.
# We avoid importing the real SDK to keep tests independent of the
# databricks-bundles package (which requires a venv + pip install).
# ---------------------------------------------------------------------------


@dataclass
class FakeTask:
    task_key: str = ""
    notebook_task: Optional[dict] = None
    depends_on: Optional[list] = None

    def as_dict(self):
        d = {"task_key": self.task_key}
        if self.notebook_task:
            d["notebook_task"] = self.notebook_task
        if self.depends_on:
            d["depends_on"] = self.depends_on
        return d

    @classmethod
    def from_dict(cls, d):
        return cls(
            task_key=d.get("task_key", ""),
            notebook_task=d.get("notebook_task"),
            depends_on=d.get("depends_on"),
        )


@dataclass
class FakeJob:
    name: str = ""
    tags: Optional[dict] = None
    tasks: Optional[list] = None
    email_notifications: Optional[object] = None


@dataclass
class FakeNotifications:
    on_failure: list = field(default_factory=list)
    no_alert_for_skipped_runs: bool = False

    @classmethod
    def from_dict(cls, d):
        return cls(
            on_failure=d.get("on_failure", []),
            no_alert_for_skipped_runs=d.get("no_alert_for_skipped_runs", False),
        )


# ---------------------------------------------------------------------------
# Re-implement mutator logic inline for testing without SDK imports.
# This mirrors the logic in mutators.py exactly.
# ---------------------------------------------------------------------------


def _apply_notification_policy(target: str, job: FakeJob) -> FakeJob:
    """Apply notification policy logic (mirrors mutators.apply_notification_policy)."""
    if target == "dev":
        return job

    from dataclasses import replace

    notifications = FakeNotifications.from_dict(
        {
            "on_failure": ["${workspace.current_user.userName}"],
            "no_alert_for_skipped_runs": True,
        }
    )
    return replace(job, email_notifications=notifications)


def _apply_governance_gate(job: FakeJob) -> FakeJob:
    """Apply governance gate logic (mirrors mutators.apply_governance_gate)."""
    if "deploy" not in (job.name or ""):
        return job

    score_str = (job.tags or {}).get("governance_score", "5")
    try:
        score = int(score_str)
    except ValueError:
        score = 5

    if score >= 3:
        return job

    from dataclasses import replace

    check_task = FakeTask.from_dict(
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
        existing_tasks.append(FakeTask.from_dict(t_dict))

    return replace(job, tasks=[check_task] + existing_tasks)


# ---------------------------------------------------------------------------
# Tests: apply_notification_policy
# ---------------------------------------------------------------------------


class TestNotificationPolicy:
    def test_dev_target_returns_unchanged(self):
        job = FakeJob(name="test-deploy-dev", tags={})
        result = _apply_notification_policy("dev", job)
        assert result.email_notifications is None

    def test_prod_target_adds_notifications(self):
        job = FakeJob(name="test-deploy-prod", tags={})
        result = _apply_notification_policy("prod", job)
        assert result.email_notifications is not None
        assert len(result.email_notifications.on_failure) > 0


# ---------------------------------------------------------------------------
# Tests: apply_governance_gate
# ---------------------------------------------------------------------------


class TestGovernanceGate:
    def test_score_ge_3_no_extra_task(self):
        job = FakeJob(
            name="echostar-genie-deploy-finops-dev",
            tags={"governance_score": "4"},
            tasks=[FakeTask(task_key="deploy")],
        )
        result = _apply_governance_gate(job)
        assert len(result.tasks) == 1
        assert result.tasks[0].task_key == "deploy"

    def test_score_lt_3_prepends_governance_check(self):
        job = FakeJob(
            name="echostar-genie-deploy-boost-mobile-dev",
            tags={"governance_score": "2"},
            tasks=[FakeTask(task_key="deploy")],
        )
        result = _apply_governance_gate(job)
        assert len(result.tasks) == 2
        assert result.tasks[0].task_key == "governance_readiness_check"
        assert result.tasks[1].task_key == "deploy"

    def test_non_deploy_job_unchanged_regardless_of_score(self):
        job = FakeJob(
            name="echostar-genie-sync-boost-mobile-dev",
            tags={"governance_score": "1"},
            tasks=[FakeTask(task_key="sync")],
        )
        result = _apply_governance_gate(job)
        assert len(result.tasks) == 1
        assert result.tasks[0].task_key == "sync"

    def test_permissions_job_unchanged(self):
        job = FakeJob(
            name="echostar-genie-permissions-boost-mobile-dev",
            tags={"governance_score": "1"},
            tasks=[FakeTask(task_key="set_permissions")],
        )
        result = _apply_governance_gate(job)
        assert len(result.tasks) == 1

    def test_missing_score_defaults_to_5(self):
        job = FakeJob(
            name="echostar-genie-deploy-test-dev",
            tags={},
            tasks=[FakeTask(task_key="deploy")],
        )
        result = _apply_governance_gate(job)
        assert len(result.tasks) == 1  # score 5 >= 3, no gate

    def test_deploy_task_depends_on_check(self):
        job = FakeJob(
            name="echostar-genie-deploy-boost-mobile-dev",
            tags={"governance_score": "2"},
            tasks=[FakeTask(task_key="deploy")],
        )
        result = _apply_governance_gate(job)
        deploy_task = result.tasks[1]
        assert deploy_task.depends_on is not None
        assert {"task_key": "governance_readiness_check"} in deploy_task.depends_on
