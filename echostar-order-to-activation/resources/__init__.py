"""
PyDABs resource loader for the order-to-activation bundle.

Registers the ingestion pipeline and orchestration job as bundle resources.
Called by Databricks CLI during bundle resolution via the python.resources
entry in databricks.yml.
"""

from databricks.bundles.core import Bundle, Resources

from resources.ingestion_pipeline import pipeline
from resources.orchestration_job import job


def load_resources(bundle: Bundle) -> Resources:
    """Entry point called by Databricks CLI during bundle resolution."""
    resources = Resources()
    resources.add_pipeline(resource_name="ingestion_pipeline", pipeline=pipeline)
    resources.add_job(resource_name="orchestration_job", job=job)
    return resources
