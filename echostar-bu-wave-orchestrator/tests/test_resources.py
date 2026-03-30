"""Tests for the BU wave orchestrator resource generator.

Tests resource generation logic in isolation using mock Bundle objects.
Does not require Databricks SDK or a workspace connection.
"""

from unittest.mock import Mock

from resources import _load_registry, _make_deploy_job, _make_permissions_job, _make_sync_job, _should_include

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def make_bundle(target="dev", wave="all"):
    b = Mock()
    b.target = target
    b.variables = {
        "wave": wave,
        "warehouse_id": "abc123",
        "uc_catalog": "test_catalog",
    }
    # Allow dict-style access on variables mock
    b.variables.get = lambda key, default=None: (
        b.variables.get(key, default) if hasattr(b.variables, "get") else default
    )
    return b


def make_bundle_with_get(target="dev", wave="all"):
    """Create a bundle mock with proper dict .get() on variables."""
    b = Mock()
    b.target = target
    variables = {
        "wave": wave,
        "warehouse_id": "abc123",
        "uc_catalog": "test_catalog",
    }
    b.variables = variables
    return b


SAMPLE_BU_WAVE1 = {
    "id": "dish-media",
    "name": "DISH Media",
    "wave": 1,
    "space_name": "dish_media_ad_ops",
    "uc_schema": "dish_media",
    "steward_group": "dish-media-data-stewards",
    "has_data": True,
    "governance_score": 4,
}

SAMPLE_BU_WAVE2_NO_DATA = {
    "id": "boost-mobile",
    "name": "Boost Mobile",
    "wave": 2,
    "space_name": "boost_mobile_subscribers",
    "uc_schema": "boost_mobile",
    "steward_group": "boost-data-stewards",
    "has_data": False,
    "governance_score": 2,
}

SAMPLE_BU_WAVE1_LOW_SCORE = {
    "id": "test-bu",
    "name": "Test BU",
    "wave": 1,
    "space_name": "test_bu",
    "uc_schema": "test_bu",
    "steward_group": "test-stewards",
    "has_data": True,
    "governance_score": 2,
}


# ---------------------------------------------------------------------------
# Tests: _should_include (wave filtering + data availability gate)
# ---------------------------------------------------------------------------


class TestShouldInclude:
    def test_wave_1_filter_includes_wave_1_bu(self):
        bundle = make_bundle_with_get(target="dev", wave="1")
        assert _should_include(SAMPLE_BU_WAVE1, bundle) is True

    def test_wave_1_filter_excludes_wave_2_bu(self):
        bundle = make_bundle_with_get(target="dev", wave="1")
        assert _should_include(SAMPLE_BU_WAVE2_NO_DATA, bundle) is False

    def test_wave_all_includes_all_bus(self):
        bundle = make_bundle_with_get(target="dev", wave="all")
        assert _should_include(SAMPLE_BU_WAVE1, bundle) is True

    def test_dev_target_excludes_no_data_bu(self):
        bundle = make_bundle_with_get(target="dev", wave="all")
        assert _should_include(SAMPLE_BU_WAVE2_NO_DATA, bundle) is False

    def test_prod_target_includes_no_data_bu(self):
        bundle = make_bundle_with_get(target="prod", wave="all")
        assert _should_include(SAMPLE_BU_WAVE2_NO_DATA, bundle) is True


# ---------------------------------------------------------------------------
# Tests: Job generation
# ---------------------------------------------------------------------------


class TestJobGeneration:
    def test_deploy_job_name_contains_bundle_target(self):
        job = _make_deploy_job(SAMPLE_BU_WAVE1)
        job_dict = job.as_dict() if hasattr(job, "as_dict") else {}
        assert "${bundle.target}" in (job_dict.get("name", "") or str(job))

    def test_sync_job_name_contains_bu_id(self):
        job = _make_sync_job(SAMPLE_BU_WAVE1)
        job_dict = job.as_dict() if hasattr(job, "as_dict") else {}
        assert "dish-media" in (job_dict.get("name", "") or str(job))

    def test_permissions_job_has_steward_group(self):
        job = _make_permissions_job(SAMPLE_BU_WAVE1)
        job_dict = job.as_dict() if hasattr(job, "as_dict") else {}
        params = job_dict.get("parameters", [])
        read_param = next((p for p in params if p.get("name") == "read_groups"), None)
        assert read_param is not None
        assert read_param["default"] == "dish-media-data-stewards"

    def test_deploy_job_has_tags(self):
        job = _make_deploy_job(SAMPLE_BU_WAVE1)
        job_dict = job.as_dict() if hasattr(job, "as_dict") else {}
        tags = job_dict.get("tags", {})
        assert tags.get("team") == "platform"
        assert tags.get("bu") == "dish-media"
        assert tags.get("wave") == "1"

    def test_each_bu_generates_three_jobs(self):
        """Verify that each BU generates deploy, sync, and permissions jobs."""
        deploy = _make_deploy_job(SAMPLE_BU_WAVE1)
        sync = _make_sync_job(SAMPLE_BU_WAVE1)
        perms = _make_permissions_job(SAMPLE_BU_WAVE1)
        assert deploy is not None
        assert sync is not None
        assert perms is not None

    def test_deploy_job_has_governance_score_tag(self):
        job = _make_deploy_job(SAMPLE_BU_WAVE1_LOW_SCORE)
        job_dict = job.as_dict() if hasattr(job, "as_dict") else {}
        tags = job_dict.get("tags", {})
        assert tags.get("governance_score") == "2"


# ---------------------------------------------------------------------------
# Tests: Registry loading
# ---------------------------------------------------------------------------


class TestRegistryLoading:
    def test_load_registry_returns_list(self):
        registry = _load_registry()
        assert isinstance(registry, list)
        assert len(registry) > 0

    def test_registry_entries_have_required_fields(self):
        registry = _load_registry()
        required_fields = {"id", "name", "wave", "space_name", "uc_schema", "steward_group"}
        for bu in registry:
            assert required_fields.issubset(bu.keys()), f"BU {bu.get('id', '?')} missing fields"
