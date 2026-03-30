# EchoStar Order-to-Activation Bundle

Production-grade Databricks Asset Bundle implementing the service-delivery
lifecycle for subscriber orders:

**Order Entry → Validation → Provisioning → Assurance → SLA Reporting**

## Architecture

| Stage | Component | Type |
|-------|-----------|------|
| Ingestion | `bronze_orders` | Lakeflow Auto-Loader (S3 → Bronze) |
| Ingestion | `silver_orders` | Lakeflow with DQ expectations |
| Ingestion | `gold_sla_metrics` | Lakeflow materialized view |
| Validation | `order_quality_check` | Workflow task (DQ gate) |
| Provisioning | `trigger_provisioning` | Workflow task (conditional) |
| Remediation | `quarantine_bad_orders` | Workflow task (conditional) |
| Assurance | `activation_monitor` | Workflow task (SLA check) |
| Reporting | SLA Dashboard | AI/BI Dashboard |
| Alerting | SLA Breach Alert | SQL Alert |

## Deployment

```bash
# Dev
databricks bundle deploy --target dev --var warehouse_id=<id>

# Prod
databricks bundle deploy --target prod --var warehouse_id=<id>
```

## Testing

```bash
cd echostar-order-to-activation
pip install -e ".[dev]"
python -m pytest tests/ -v
```
