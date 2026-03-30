"""
Load bundle resources from the BU registry.

Why this file exists:
    The 19-BU rollout requires generating nearly-identical Genie deploy,
    sync, and permissions jobs for each BU. Maintaining 19 separate YAML
    files is unmaintainable — they diverge immediately. This module reads
    bu_registry.yml and programmatically generates one job triplet per BU:
      - <bu_id>_deploy_genie_space
      - <bu_id>_sync_genie_space
      - <bu_id>_set_genie_permissions

    Wave filtering: if bundle.variables.wave != "all", only BUs with
    matching wave numbers are included. This allows wave-by-wave deployment
    without changing code or YAML.

    Data availability gate: BUs with has_data=false are skipped when the
    target is "dev". They are always included in prod and staging targets.
    This prevents dev deploys from failing on BUs whose data pipelines
    have not yet landed.
"""

from pathlib import Path
from typing import Any

import yaml
from databricks.bundles.core import Bundle, Resources
from databricks.bundles.jobs import Job


def _load_registry() -> list[dict[str, Any]]:
    registry_path = Path(__file__).parent.parent / "bu_registry.yml"
    with open(registry_path) as f:
        data = yaml.safe_load(f)
    return data["business_units"]


def _should_include(bu: dict, bundle: Bundle) -> bool:
    """Return True if this BU should be included given the current target and wave filter."""
    wave_filter = bundle.variables.get("wave", "all")
    if wave_filter != "all" and str(bu["wave"]) != str(wave_filter):
        return False
    # Skip BUs without data in dev to prevent deploy failures.
    if bundle.target == "dev" and not bu.get("has_data", True):
        return False
    return True


def _make_deploy_job(bu: dict) -> Job:
    """Generate the Genie deploy job for a single BU."""
    return Job.from_dict(
        {
            "name": f"echostar-genie-deploy-{bu['id']}-${{bundle.target}}",
            "description": (
                f"Deploys the {bu['name']} Genie Space from the serialized JSON config. "
                f"Wave {bu['wave']}. UC schema: ${{var.uc_catalog}}.{bu['uc_schema']}."
            ),
            "tags": {
                "team": "platform",
                "workstream": "governance",
                "bu": bu["id"],
                "wave": str(bu["wave"]),
                "governance_score": str(bu.get("governance_score", 5)),
            },
            "tasks": [
                {
                    "task_key": "deploy",
                    "notebook_task": {
                        "notebook_path": "./src/deploy_genie_space.py",
                        "base_parameters": {
                            "warehouse_id": "{{job.parameters.warehouse_id}}",
                            "space_title": "{{job.parameters.space_title}}",
                            "space_config": "{{job.parameters.space_config}}",
                        },
                    },
                }
            ],
            "parameters": [
                {"name": "warehouse_id", "default": "${var.warehouse_id}"},
                {"name": "space_title", "default": bu["name"]},
                {"name": "space_config", "default": bu["space_name"]},
                {"name": "uc_schema", "default": bu["uc_schema"]},
            ],
        }
    )


def _make_sync_job(bu: dict) -> Job:
    """Generate the Genie sync job for a single BU."""
    return Job.from_dict(
        {
            "name": f"echostar-genie-sync-{bu['id']}-${{bundle.target}}",
            "description": (
                f"Syncs live {bu['name']} Genie Space edits back to GitLab. "
                f"Run after stewards edit the space in the UI."
            ),
            "tags": {
                "team": "platform",
                "workstream": "governance",
                "bu": bu["id"],
                "wave": str(bu["wave"]),
            },
            "tasks": [
                {
                    "task_key": "sync",
                    "notebook_task": {
                        "notebook_path": "./src/sync_genie_space.py",
                        "base_parameters": {
                            "space_name": "{{job.parameters.space_name}}",
                            "space_title": "{{job.parameters.space_title}}",
                            "git_repo": "{{job.parameters.git_repo}}",
                            "git_branch": "{{job.parameters.git_branch}}",
                            "git_base_url": "{{job.parameters.git_base_url}}",
                            "secret_scope": "{{job.parameters.secret_scope}}",
                            "secret_key": "{{job.parameters.secret_key}}",
                            "create_review": "{{job.parameters.create_review}}",
                        },
                    },
                }
            ],
            "parameters": [
                {"name": "space_name", "default": bu["space_name"]},
                {"name": "space_title", "default": bu["name"]},
                {"name": "git_repo", "default": "${var.git_repo}"},
                {"name": "git_branch", "default": "${var.git_branch}"},
                {"name": "git_base_url", "default": "${var.git_base_url}"},
                {"name": "secret_scope", "default": "${var.git_secret_scope}"},
                {"name": "secret_key", "default": "${var.git_secret_key}"},
                {"name": "create_review", "default": "false"},
            ],
        }
    )


def _make_permissions_job(bu: dict) -> Job:
    """Generate the Genie permissions job for a single BU."""
    return Job.from_dict(
        {
            "name": f"echostar-genie-permissions-{bu['id']}-${{bundle.target}}",
            "description": (
                f"Applies ACLs to the {bu['name']} Genie Space. "
                f"Steward group: {bu['steward_group']}. "
                f"Slug: genie (not genie-spaces)."
            ),
            "tags": {
                "team": "platform",
                "workstream": "governance",
                "bu": bu["id"],
                "wave": str(bu["wave"]),
            },
            "tasks": [
                {
                    "task_key": "set_permissions",
                    "notebook_task": {
                        "notebook_path": "./src/set_genie_permissions.py",
                        "base_parameters": {
                            "space_id": "{{job.parameters.space_id}}",
                            "read_groups": "{{job.parameters.read_groups}}",
                            "manage_groups": "{{job.parameters.manage_groups}}",
                        },
                    },
                }
            ],
            "parameters": [
                {"name": "space_id", "default": ""},
                {"name": "read_groups", "default": bu["steward_group"]},
                {"name": "manage_groups", "default": "data-platform"},
            ],
        }
    )


def load_resources(bundle: Bundle) -> Resources:
    """Entry point called by Databricks CLI during bundle resolution."""
    registry = _load_registry()
    resources = Resources()

    for bu in registry:
        if not _should_include(bu, bundle):
            continue

        bu_key = bu["id"].replace("-", "_")
        resources.add_job(
            resource_name=f"{bu_key}_deploy_genie_space",
            job=_make_deploy_job(bu),
        )
        resources.add_job(
            resource_name=f"{bu_key}_sync_genie_space",
            job=_make_sync_job(bu),
        )
        resources.add_job(
            resource_name=f"{bu_key}_set_genie_permissions",
            job=_make_permissions_job(bu),
        )

    return resources
