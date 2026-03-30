# EchoStar NetOps Anomaly Detection & Demand Forecasting

Production-grade Databricks Asset Bundle implementing the full ML lifecycle
for network operations intelligence.

## Architecture

```
Streaming ingest  →  Feature engineering  →  Model training (weekly)
                                                      ↓
                 Anomaly scoring (every 15 min) ←  Champion model (UC registry)
                 Demand forecasting (hourly)    ←  Champion model
                          ↓                              ↓
                    Alert rules                 Lakehouse Monitoring
                    Ops dashboard               (data drift + model drift)
```

## Components

| Resource | Type | Schedule |
|----------|------|----------|
| `echostar_netops_telemetry_pipeline` | Lakeflow (continuous) | Always-on |
| `echostar_netops_model_training` | Workflow Job | Weekly (Mon 02:00 UTC) |
| `echostar_netops_scoring` | Workflow Job | Every 15 minutes |
| `echostar_netops_post_deploy` | Workflow Job | Manual (once after deploy) |
| `netops_anomaly_score_alert` | SQL Alert | Every 15 minutes |
| `netops_capacity_headroom_alert` | SQL Alert | Hourly |
| `netops_ops_dashboard` | AI/BI Dashboard | On-demand |

## Deployment

```bash
# Dev
databricks bundle deploy -t dev --var warehouse_id=<id>
databricks bundle run post_deploy_job -t dev
databricks bundle run training_job -t dev

# Prod
databricks bundle deploy -t prod --var warehouse_id=<id>
databricks bundle run post_deploy_job -t prod
```
