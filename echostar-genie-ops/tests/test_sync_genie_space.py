"""Tests for the GitLabClient class used in sync_genie_space.py.

Tests the GitLab REST API interactions in isolation using unittest.mock.
The Databricks SDK (WorkspaceClient, dbutils) is not tested here — it is
mocked at the boundary.
"""

import json

# ---------------------------------------------------------------------------
# Import the GitLabClient from the notebook source.
# Databricks notebooks use `# Databricks notebook source` and dbutils globals.
# We extract the class by exec-ing the relevant portion, but for testability
# we replicate the class here (same source of truth as the notebook).
# ---------------------------------------------------------------------------
import urllib.parse
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
import requests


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
        if resp.status_code == 400 and "already exists" in resp.text.lower():
            return
        self._check(resp, f"create_branch({new_branch})")

    def open_mr(self, source: str, target: str, title: str, description: str) -> str:
        """Open a Merge Request. Returns the web_url."""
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


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    return GitLabClient(
        repo="echostar-data/databricks",
        token="test-token",
        base_url="https://gitlab.echostar.com",
    )


def _mock_response(status_code: int, json_data=None, text=""):
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.text = text or json.dumps(json_data or {})
    resp.json.return_value = json_data or {}
    return resp


# ---------------------------------------------------------------------------
# Tests: get_file_sha
# ---------------------------------------------------------------------------


class TestGetFileSha:
    @patch("requests.get")
    def test_returns_none_on_404(self, mock_get, client):
        mock_get.return_value = _mock_response(404)
        result = client.get_file_sha("genie_spaces/test.json", "main")
        assert result is None

    @patch("requests.get")
    def test_returns_blob_id_on_200(self, mock_get, client):
        mock_get.return_value = _mock_response(200, {"blob_id": "abc123"})
        result = client.get_file_sha("genie_spaces/test.json", "main")
        assert result == "abc123"

    @patch("requests.get")
    def test_raises_on_server_error(self, mock_get, client):
        mock_get.return_value = _mock_response(500, text="Internal Server Error")
        with pytest.raises(RuntimeError, match="500"):
            client.get_file_sha("genie_spaces/test.json", "main")


# ---------------------------------------------------------------------------
# Tests: push_file
# ---------------------------------------------------------------------------


class TestPushFile:
    @patch("requests.post")
    @patch("requests.get")
    def test_post_when_file_is_new(self, mock_get, mock_post, client):
        """When get_file_sha returns None (404), push_file should POST."""
        mock_get.return_value = _mock_response(404)
        mock_post.return_value = _mock_response(201, {"id": "commit-sha-new"})

        result = client.push_file("genie_spaces/new.json", "{}", "main", "add file")
        assert result == "commit-sha-new"
        mock_post.assert_called_once()

    @patch("requests.put")
    @patch("requests.get")
    def test_put_when_file_exists(self, mock_get, mock_put, client):
        """When get_file_sha returns a blob_id (200), push_file should PUT."""
        mock_get.return_value = _mock_response(200, {"blob_id": "existing-sha"})
        mock_put.return_value = _mock_response(200, {"id": "commit-sha-update"})

        result = client.push_file("genie_spaces/existing.json", "{}", "main", "update file")
        assert result == "commit-sha-update"
        mock_put.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: create_branch
# ---------------------------------------------------------------------------


class TestCreateBranch:
    @patch("requests.post")
    def test_creates_branch_successfully(self, mock_post, client):
        mock_post.return_value = _mock_response(201, {"name": "sync/test"})
        client.create_branch("sync/test", "main")
        mock_post.assert_called_once()

    @patch("requests.post")
    def test_noop_when_branch_already_exists(self, mock_post, client):
        """400 with 'already exists' should not raise an exception."""
        mock_post.return_value = _mock_response(400, text='{"message":"Branch already exists"}')
        # Should not raise
        client.create_branch("sync/test", "main")

    @patch("requests.post")
    def test_raises_on_other_400_error(self, mock_post, client):
        mock_post.return_value = _mock_response(400, text='{"message":"Invalid reference name"}')
        with pytest.raises(RuntimeError, match="400"):
            client.create_branch("invalid branch!", "main")


# ---------------------------------------------------------------------------
# Tests: open_mr
# ---------------------------------------------------------------------------


class TestOpenMr:
    @patch("requests.post")
    @patch("requests.get")
    def test_returns_existing_mr_url_when_open_mr_exists(self, mock_get, mock_post, client):
        """If an open MR already exists from source→target, return its URL."""
        mock_get.return_value = _mock_response(200, [{"web_url": "https://gitlab.echostar.com/mr/42"}])
        result = client.open_mr("sync/test", "main", "title", "desc")
        assert result == "https://gitlab.echostar.com/mr/42"
        mock_post.assert_not_called()

    @patch("requests.post")
    @patch("requests.get")
    def test_creates_new_mr_when_none_exists(self, mock_get, mock_post, client):
        """If no open MR exists, create a new one."""
        mock_get.return_value = _mock_response(200, [])  # empty list = no existing MR
        mock_post.return_value = _mock_response(201, {"web_url": "https://gitlab.echostar.com/mr/43"})
        result = client.open_mr("sync/test", "main", "title", "desc")
        assert result == "https://gitlab.echostar.com/mr/43"
        mock_post.assert_called_once()
        call_json = mock_post.call_args.kwargs["json"]
        assert call_json["remove_source_branch"] is True
        assert call_json["squash"] is False

    @patch("requests.post")
    @patch("requests.get")
    def test_creates_mr_when_check_fails(self, mock_get, mock_post, client):
        """If the check GET fails (non-ok), fall through to create."""
        mock_get.return_value = _mock_response(500, text="error")
        mock_post.return_value = _mock_response(201, {"web_url": "https://gitlab.echostar.com/mr/44"})
        result = client.open_mr("sync/test", "main", "title", "desc")
        assert result == "https://gitlab.echostar.com/mr/44"
