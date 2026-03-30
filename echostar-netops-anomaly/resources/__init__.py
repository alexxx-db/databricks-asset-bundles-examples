"""
PyDABs resource loader for the netops-anomaly bundle.

Registers all Python-defined resources: streaming pipeline, training job,
scoring job, and post-deploy job. YAML resources (alerts, dashboard, schema,
registered_models, experiment) are loaded via the include directive in
databricks.yml.

NOTE: DABs constraint — tags on Apps resources are silently dropped (GitHub
#3131). This bundle does not include an App resource, but any future additions
must embed ${bundle.target} directly in the app name field.
"""

from databricks.bundles.core import Bundle, Resources

from resources.post_deploy_job import job as post_deploy_job
from resources.scoring_job import job as scoring_job
from resources.streaming_pipeline import pipeline as streaming_pipeline
from resources.training_job import job as training_job


def load_resources(bundle: Bundle) -> Resources:
    """Entry point called by Databricks CLI during bundle resolution."""
    resources = Resources()
    resources.add_pipeline(resource_name="streaming_pipeline", pipeline=streaming_pipeline)
    resources.add_job(resource_name="training_job", job=training_job)
    resources.add_job(resource_name="scoring_job", job=scoring_job)
    resources.add_job(resource_name="post_deploy_job", job=post_deploy_job)
    return resources
