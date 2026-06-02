# Priocraft

Priocraft is a production-oriented distributed task queue with FastAPI, Redis ZSET queues, async PostgreSQL
persistence, multiprocessing workers, Prometheus metrics, and an XGBoost scoring pipeline.

## What This Project Does

This system accepts jobs through an API, scores them with an ML-based priority model, stores them in
Redis sorted-set queues, and processes them with separate worker processes. PostgreSQL keeps durable
job and worker history, while the dashboard shows queue depth, throughput, latency, and failures.

Typical use cases include report generation, ETL tasks, notifications, cleanup jobs, and system sync
work that should run asynchronously outside the request path.

## How It Works

```mermaid
flowchart TD
    User[User / Operator] --> Dashboard[React Dashboard]
    Dashboard -->|OAuth PKCE / Bearer token| API[FastAPI Backend]
    API --> Auth[OIDC/JWKS Auth Validation]
    API --> Validate[Pydantic Request Validation]
    Validate --> ML[ML Scoring Layer]
    ML -->|priority score + confidence| Redis[(Redis ZSET Queues)]
    Validate --> Postgres[(PostgreSQL Jobs Table)]

    Redis -->|Lua EVALSHA atomic claim| Worker[Multiprocessing Worker Pool]
    Worker -->|RUNNING / COMPLETED / FAILED / DEAD| Redis
    Worker -->|durable job + worker updates| Postgres
    Worker --> DLQ[(Redis Dead Letter Queues)]

    API --> Metrics[Metrics Endpoint]
    Redis --> Metrics
    Postgres --> Metrics
    Metrics --> Dashboard
    Metrics --> Prometheus[Prometheus]

    MLTrain[ML Training Scripts] --> Model[(Joblib Model Artifact)]
    Model --> ML
```

Job lifecycle:

```mermaid
stateDiagram-v2
    [*] --> PENDING: job submitted
    PENDING --> CLAIMED: worker claims via Lua
    CLAIMED --> RUNNING: worker starts execution
    RUNNING --> COMPLETED: success
    RUNNING --> FAILED: timeout or execution error
    FAILED --> PENDING: retry attempt < 3
    FAILED --> DEAD: retry attempt >= 3
    DEAD --> [*]
    COMPLETED --> [*]
```

## Run locally

```bash
cd priocraft
cp .env.example .env
# Edit .env and replace JWT_SECRET/POSTGRES_PASSWORD with local random values.
docker compose -f infra/docker-compose.yml up --build
```

Create a development JWT:

```bash
set -a
source .env
set +a
python - <<'PY'
import os
from jose import jwt
print(jwt.encode({"sub": "dev-user"}, os.environ["JWT_SECRET"], algorithm="HS256"))
PY
```

Local development uses a signed HS256 token only when OIDC is not configured. Production mode requires
`OIDC_ISSUER_URL` and `OIDC_AUDIENCE`; the API rejects requests if production auth is not configured.

The API is available at `http://localhost:8000`, Prometheus at `http://localhost:9090`,
and the frontend can be started with:

```bash
cd frontend
npm install
npm run dev
```

## Deployment Shape

Vercel is a good fit for the React dashboard only. The API and workers should run on a platform that
supports long-running services or background workers.

Recommended split:

```text
Vercel:
  frontend/

Render, Railway, Fly.io, ECS, or Cloud Run:
  FastAPI backend
  worker process

Managed services:
  PostgreSQL
  Redis
```

Production backend environment:

```bash
ENVIRONMENT=production
DATABASE_URL=postgresql+asyncpg://...
REDIS_URL=redis://...
OIDC_ISSUER_URL=https://your-issuer.example.com/
OIDC_AUDIENCE=https://api.your-domain.com
CORS_ALLOWED_ORIGINS=["https://your-dashboard-domain.com"]
ALLOWED_HOSTS=["api.your-domain.com"]
```

Vercel frontend environment:

```bash
VITE_API_BASE=https://api.your-domain.com
VITE_AUTH_ISSUER=https://your-issuer.example.com
VITE_AUTH_CLIENT_ID=your-spa-client-id
VITE_AUTH_AUDIENCE=https://api.your-domain.com
```

## Design notes

- Jobs are stored in one Redis sorted set per `job_type`; metadata is stored in `job:{job_id}` hashes.
- Atomic claiming is a Redis Lua script loaded at startup and invoked with `EVALSHA`.
- Idempotency responses are cached for 24 hours under `idempotency:{key}`.
- Completed and failed Redis job hashes expire after 7 days; pending and running jobs do not.
- Workers are separate Python processes and maintain PostgreSQL registrations plus Redis heartbeats.
- ML scoring can be disabled with `ML_SCORING_ENABLED=false` for FIFO benchmarking.
- All backend and worker timestamps use `datetime.now(timezone.utc)`.

## Public release checklist

- Configure an OIDC provider such as Auth0, Okta, Keycloak, Clerk, Cognito, or Supabase Auth.
- Set `OIDC_ISSUER_URL`, `OIDC_AUDIENCE`, and optionally `OIDC_JWKS_URL` for the API.
- Set `VITE_AUTH_ISSUER`, `VITE_AUTH_CLIENT_ID`, and `VITE_AUTH_AUDIENCE` for the dashboard.
- Set production secrets in your hosting provider, not in Git.
- Restrict `CORS_ALLOWED_ORIGINS` to your deployed frontend domain.
- Restrict `ALLOWED_HOSTS` to your deployed API domain.
- Use HTTPS and short-lived access tokens.
- Use managed PostgreSQL/Redis credentials instead of local compose defaults.
- Train and publish a real model artifact, or explicitly run fallback scoring.

## Production Auth

The dashboard supports Authorization Code with PKCE. The browser redirects users to your OIDC
provider, exchanges the code for an access token, and sends that token to the API. The API validates
the token signature with JWKS and checks issuer plus audience.

Example production environment:

```bash
ENVIRONMENT=production
OIDC_ISSUER_URL=https://your-tenant.auth0.com/
OIDC_AUDIENCE=https://api.your-domain.com
CORS_ALLOWED_ORIGINS=["https://your-dashboard-domain.com"]
ALLOWED_HOSTS=["api.your-domain.com"]
```

Frontend build environment:

```bash
VITE_API_BASE=https://api.your-domain.com
VITE_AUTH_ISSUER=https://your-tenant.auth0.com
VITE_AUTH_CLIENT_ID=your-spa-client-id
VITE_AUTH_AUDIENCE=https://api.your-domain.com
```

## Training

```bash
python -m ml.train
python -m ml.evaluate
```

The trainer creates 50,000 synthetic samples with `random_state=42`, tunes XGBoost, logs MAE/R2,
and writes `ml/models/model_{version}.joblib` plus a `latest.joblib` symlink.
