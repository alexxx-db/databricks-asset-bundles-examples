# Databricks notebook source

# COMMAND ----------

# MAGIC %md
# MAGIC # Sync Genie Space to GitLab
# MAGIC
# MAGIC This notebook reads the live serialized definition of a deployed Genie space
# MAGIC via the Genie Management API and commits it back to GitLab. Run this after
# MAGIC data stewards have refined the space in the Databricks UI.
# MAGIC
# MAGIC **Why this is needed:** Genie Spaces are not a native DAB resource type (as of
# MAGIC CLI 0.263+). The space definition lives in the workspace after deployment, and
# MAGIC stewards can edit instructions, example queries, and SQL expressions directly
# MAGIC in the UI. Without a sync step, every subsequent `bundle deploy` overwrites
# MAGIC the stewards' work with the stale repo state.
# MAGIC
# MAGIC **Round-trip contract:** The deploy notebook writes `serialized_space` JSON
# MAGIC and calls `create_space` / `update_space`. This notebook calls
# MAGIC `get_space(include_serialized_space=True)` and commits the same blob back to
# MAGIC the same file path. No transformation is applied, which avoids divergence.
# MAGIC
# MAGIC **Two modes:**
# MAGIC - **Direct push** (`create_review=false`): commits straight to the target branch.
# MAGIC - **MR mode** (`create_review=true`): creates a `sync/<space_name>` branch and
# MAGIC   opens a GitLab Merge Request for engineer review before merge. The branch
# MAGIC   name is deterministic so repeated sync runs update an existing open MR rather
# MAGIC   than creating duplicates.
# MAGIC
# MAGIC ## Parameters
# MAGIC
# MAGIC | Parameter | Description |
# MAGIC |-----------|-------------|
# MAGIC | `space_name` | Filename stem under `genie_spaces/` (e.g. `finops_example`) |
# MAGIC | `space_title` | Space title as used at deploy time, for state file lookup |
# MAGIC | `git_repo` | GitLab group/project path (e.g. `echostar-data/databricks`) |
# MAGIC | `git_branch` | Target branch (default: `main`) |
# MAGIC | `git_base_url` | GitLab instance URL (default: `https://gitlab.echostar.com`) |
# MAGIC | `secret_scope` | Databricks secrets scope holding the GitLab PAT |
# MAGIC | `secret_key` | Key within that scope (default: `gitlab_pat`) |
# MAGIC | `create_review` | `true` → open an MR; `false` → push directly |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 1 — Parameter Ingestion
# MAGIC
# MAGIC Read widget parameters from the DABs job definition. These are passed via
# MAGIC `base_parameters` in the job YAML and can be overridden at run time with
# MAGIC `databricks bundle run sync_genie_space -p space_name=...`.
# MAGIC
# MAGIC Defaults are applied for optional parameters so the job can run with
# MAGIC minimal configuration. The GitLab PAT is never printed — it is read from
# MAGIC Databricks secrets in Step 5.

# COMMAND ----------

import json
import os
import urllib.parse
from datetime import datetime, timezone
from typing import Optional

import requests
from databricks.sdk import WorkspaceClient

# COMMAND ----------

space_name = dbutils.widgets.get("space_name")  # noqa: F821
space_title = dbutils.widgets.get("space_title")  # noqa: F821
git_repo = dbutils.widgets.get("git_repo")  # noqa: F821
git_branch = dbutils.widgets.get("git_branch")  # noqa: F821
git_base_url = dbutils.widgets.get("git_base_url")  # noqa: F821
secret_scope = dbutils.widgets.get("secret_scope")  # noqa: F821
secret_key = dbutils.widgets.get("secret_key")  # noqa: F821
create_review = dbutils.widgets.get("create_review")  # noqa: F821

git_branch = git_branch or "main"
git_base_url = git_base_url or "https://gitlab.echostar.com"
secret_key = secret_key or "gitlab_pat"
create_review = create_review.strip().lower() == "true"

git_base_url = git_base_url.rstrip("/")

print(f"space_name:    {space_name}")
print(f"space_title:   {space_title}")
print(f"git_repo:      {git_repo}")
print(f"git_branch:    {git_branch}")
print(f"git_base_url:  {git_base_url}")
print(f"secret_scope:  {secret_scope}")
print(f"secret_key:    {secret_key}")
print(f"create_review: {create_review}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 2 — Resolve space_id from State File
# MAGIC
# MAGIC The `deploy_genie_space` notebook persists the newly-created space ID to a
# MAGIC workspace-filesystem state file at:
# MAGIC
# MAGIC ```
# MAGIC /Workspace/Users/<deploying_user>/.genie_space_state/<Space_Title_underscored>.id
# MAGIC ```
# MAGIC
# MAGIC This file lives **outside** the bundle sync directory by design —
# MAGIC `bundle deploy` deletes anything inside the sync dir that is not in the
# MAGIC local source tree. The state file persists across deploys so we always
# MAGIC know the space ID without requiring it as an explicit parameter.

# COMMAND ----------

w = WorkspaceClient()
username = w.current_user.me().user_name
state_dir = f"/Workspace/Users/{username}/.genie_space_state"
state_file = os.path.join(state_dir, f"{space_title.replace(' ', '_')}.id")

print(f"\nLooking for state file: {state_file}")

try:
    with open(state_file) as f:
        space_id = f.read().strip()
    if not space_id:
        raise RuntimeError("State file is empty.")
    print(f"Resolved space_id: {space_id}")
except FileNotFoundError:
    raise RuntimeError(
        f"State file not found: {state_file}\n"
        "The space must be deployed at least once by deploy_genie_space.py before syncing.\n"
        f"Ensure space_title='{space_title}' exactly matches the value used at deploy time."
    ) from None

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 3 — Fetch Serialized Space Definition
# MAGIC
# MAGIC `include_serialized_space=True` is **mandatory**. Without it, `get_space()`
# MAGIC returns only metadata (title, warehouse_id, description) and omits all
# MAGIC instructions, example SQL pairs, sample questions, and table configs —
# MAGIC exactly the content that stewards edit in the UI.
# MAGIC
# MAGIC After fetching, we validate the response:
# MAGIC 1. Assert `serialized_space` is not None or empty.
# MAGIC 2. Round-trip validate: `json.loads()` must succeed (catches malformed API content).
# MAGIC 3. Print byte count for audit logging.

# COMMAND ----------

print(f"\nFetching Genie space {space_id} ...")
space = w.genie.get_space(space_id, include_serialized_space=True)

if not space.serialized_space:
    raise RuntimeError(
        "get_space() returned no serialized_space content. "
        "Verify that the space ID is correct and that the space has content."
    )

try:
    json.loads(space.serialized_space)
except json.JSONDecodeError as e:
    raise RuntimeError(f"serialized_space is not valid JSON: {e}") from e

print(f"Fetched space: '{space.title}'  ({len(space.serialized_space)} bytes)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 4 — GitLab Client Implementation
# MAGIC
# MAGIC This class is defined inline in the notebook (not imported from a module)
# MAGIC because DABs notebook tasks execute in the workspace filesystem where
# MAGIC arbitrary Python imports are not available. The class encapsulates the four
# MAGIC GitLab REST API operations needed for the sync workflow:
# MAGIC
# MAGIC | Method | Purpose |
# MAGIC |--------|---------|
# MAGIC | `get_file_sha` | Check if a file exists on a branch (blob_id or None) |
# MAGIC | `push_file` | Create (POST) or update (PUT) a file on a branch |
# MAGIC | `create_branch` | Create a sync branch; no-op if it already exists |
# MAGIC | `open_mr` | Open a Merge Request; returns existing MR URL if one is already open |
# MAGIC
# MAGIC The project ID in all URL paths is URL-encoded (`group%2Fproject`),
# MAGIC which is required by the GitLab v4 API.

# COMMAND ----------


class GitLabClient:
    """Minimal GitLab REST API client for Genie space sync operations."""

    def __init__(self, repo: str, token: str, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.project_id = urllib.parse.quote(repo, safe="")
        self.headers = {"PRIVATE-TOKEN": token}

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/v4/projects/{self.project_id}{path}"

    def _check(self, resp: requests.Response, context: str) -> dict:
        if not resp.ok:
            raise RuntimeError(f"GitLab API error [{context}]: {resp.status_code} {resp.text[:400]}")
        return resp.json()

    def get_file_sha(self, path: str, branch: str) -> Optional[str]:
        """Return blob_id if file exists on branch, else None."""
        resp = requests.get(
            self._url(f"/repository/files/{urllib.parse.quote(path, safe='')}"),
            params={"ref": branch},
            headers=self.headers,
            timeout=30,
        )
        if resp.status_code == 404:
            return None
        self._check(resp, f"get_file_sha({path})")
        return resp.json().get("blob_id")

    def push_file(self, path: str, content: str, branch: str, message: str) -> str:
        """Create or update a file. POST if new, PUT if existing. Returns commit SHA."""
        encoded_path = urllib.parse.quote(path, safe="")
        existing_sha = self.get_file_sha(path, branch)
        method = requests.put if existing_sha else requests.post
        resp = method(
            self._url(f"/repository/files/{encoded_path}"),
            headers=self.headers,
            json={
                "branch": branch,
                "content": content,
                "commit_message": message,
                "encoding": "text",
            },
            timeout=30,
        )
        data = self._check(resp, f"push_file({path})")
        return data.get("id", "")

    def create_branch(self, new_branch: str, from_branch: str) -> None:
        """Create new_branch from from_branch HEAD. No-op if branch already exists."""
        resp = requests.post(
            self._url("/repository/branches"),
            headers=self.headers,
            json={"branch": new_branch, "ref": from_branch},
            timeout=30,
        )
        # 400 "already exists" is a no-op, not an error.
        if resp.status_code == 400 and "already exists" in resp.text.lower():
            return
        self._check(resp, f"create_branch({new_branch})")

    def open_mr(self, source: str, target: str, title: str, description: str) -> str:
        """Open a Merge Request. Returns the web_url.

        If an open MR already exists from source→target, returns the existing
        MR's web_url instead of creating a duplicate.
        """
        # Check for existing open MR first.
        check_resp = requests.get(
            self._url("/merge_requests"),
            params={
                "state": "opened",
                "source_branch": source,
                "target_branch": target,
            },
            headers=self.headers,
            timeout=30,
        )
        if check_resp.ok:
            existing = check_resp.json()
            if existing:
                return existing[0]["web_url"]

        # No existing MR — create one.
        resp = requests.post(
            self._url("/merge_requests"),
            headers=self.headers,
            json={
                "source_branch": source,
                "target_branch": target,
                "title": title,
                "description": description,
                "remove_source_branch": True,
                "squash": False,
            },
            timeout=30,
        )
        data = self._check(resp, "open_mr")
        return data["web_url"]


# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 5 — Branch Resolution and Push
# MAGIC
# MAGIC If `create_review=true`, we push to a short-lived sync branch and then open
# MAGIC an MR targeting `git_branch` (e.g. `main`). This lets engineers review
# MAGIC what the steward changed before it merges.
# MAGIC
# MAGIC The branch name is **deterministic** per space (`sync/<space_name>`) so
# MAGIC repeated sync runs push to the same branch, updating the existing MR.
# MAGIC This prevents a pile-up of duplicate MRs.

# COMMAND ----------

git_token = dbutils.secrets.get(scope=secret_scope, key=secret_key)  # noqa: F821
git_client = GitLabClient(git_repo, git_token, git_base_url)

if create_review:
    sync_branch = f"sync/{space_name}"
    print(f"\nCreating/updating sync branch: {sync_branch} (base: {git_branch})")
    git_client.create_branch(sync_branch, git_branch)
    push_target = sync_branch
else:
    push_target = git_branch
    print(f"\nPushing directly to branch: {push_target}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 6 — Commit
# MAGIC
# MAGIC Pretty-print the JSON before writing so that GitLab diffs are readable.
# MAGIC The round-trip through `json.loads` / `json.dumps` is safe because we
# MAGIC already validated the content in Step 3.

# COMMAND ----------

pretty_content = json.dumps(json.loads(space.serialized_space), indent=2, ensure_ascii=False)

repo_file_path = f"genie_spaces/{space_name}.json"
commit_message = (
    f"chore: sync Genie space '{space.title}' from workspace\n\n"
    f"Space ID: {space_id}\n"
    f"Synced at: {datetime.now(timezone.utc).isoformat()}\n"
    f"Synced by: {username}"
)

print(f"\nWriting {len(pretty_content)} bytes to {repo_file_path} on branch {push_target} ...")
commit_result = git_client.push_file(
    path=repo_file_path,
    content=pretty_content,
    branch=push_target,
    message=commit_message,
)
print(f"Committed: {commit_result}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 7 — Open MR if Requested
# MAGIC
# MAGIC The MR description includes all provenance information so reviewers can
# MAGIC trace the sync back to the exact space and user who triggered it.

# COMMAND ----------

review_url = None

if create_review:
    review_title = f"sync: Genie space '{space.title}' from workspace"
    review_body = (
        f"Automated sync of Genie space **{space.title}** back to git.\n\n"
        f"- Space ID: `{space_id}`\n"
        f"- Synced at: {datetime.now(timezone.utc).isoformat()}\n"
        f"- Synced by: {username}\n"
        f"- File: `{repo_file_path}`\n\n"
        "Review the diff to verify SME edits. After merge, run the deploy job "
        "to promote these changes to other targets."
    )

    review_url = git_client.open_mr(
        source=push_target,
        target=git_branch,
        title=review_title,
        description=review_body,
    )
    print(f"\nMerge Request: {review_url}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 8 — Summary
# MAGIC
# MAGIC Print a formatted summary with all provenance information and next steps.

# COMMAND ----------

workspace_host = w.config.host.rstrip("/")
space_url = f"{workspace_host}/genie/rooms/{space_id}"

print("\n" + "=" * 60)
print("Sync complete.")
print(f"  Space:       {space.title}  ({space_id})")
print(f"  Space URL:   {space_url}")
print(f"  Repo file:   {repo_file_path}")
print(f"  Branch:      {push_target}")
if review_url:
    print(f"  MR URL:      {review_url}")
print("=" * 60)
print()
print("Next steps:")
if create_review:
    print(f"  1. Review and merge the MR at: {review_url}")
    print("  2. After merge, run the deploy job to push changes to other targets.")
else:
    print("  1. Run the deploy job to push this config to other targets if needed.")
