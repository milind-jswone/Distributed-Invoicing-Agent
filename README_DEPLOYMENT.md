# GCP Cloud Run Deployment Notes

## Required Environment Variables

Set these in Cloud Run. Prefer mapping them from Google Secret Manager.

- `LLM_API_KEY`
- `LLM_GATEWAY_URL`
- `JOMS_TOKEN`
- `ZOHO_CLIENT_ID`
- `ZOHO_CLIENT_SECRET`
- `ZOHO_REFRESH_TOKEN`
- `ZOHO_ORG_ID`
- `ZOHO_TAX_ID_194Q`
- `ZOHO_REDIRECT_URI`
- `POWER_AUTOMATE_SHARED_SECRET`

## Webhook Authentication

If `POWER_AUTOMATE_SHARED_SECRET` is set, Power Automate must send this header:

```text
x-webhook-secret: <secret value>
```

## Health Check

Cloud Run can verify the service using:

```text
GET /healthz
```

## Local Docker Test

```bash
docker build -t distributed-invoicing-agent .
docker run --env-file .env -p 8080:8080 distributed-invoicing-agent
```

Open:

```text
http://localhost:8080/healthz
```

## Cloud Run Source Deploy

```bash
gcloud run deploy distributed-invoicing-agent \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated
```

Configure the environment variables or Secret Manager mappings before sending real Power Automate traffic.

## SAP Script

`new_sap.py` depends on Windows SAP GUI automation and `pywin32`, so it is intentionally excluded from the Cloud Run image. Use `requirements-sap.txt` only on the Windows machine that runs SAP GUI automation.
