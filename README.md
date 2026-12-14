# Heart Disease Risk Screener

[![CI](https://github.com/AilaNikrftr/heart-disease-risk-screener/actions/workflows/ci.yml/badge.svg)](https://github.com/AilaNikrftr/heart-disease-risk-screener/actions/workflows/ci.yml)

A full-stack web app that screens adults for coronary heart disease risk from nine routine measurements: age, sex, BMI, blood pressure, cholesterol, smoking and diabetes.

- **Model:** scikit-learn logistic regression trained on the CDC's **NHANES 2015–2016** survey (adults 20+)
- **API:** FastAPI, with screenings stored in SQLite
- **Gateway:** Node.js + TypeScript **Fastify** service in front of the API (validation, rate limiting, request ids, MySQL audit log, **Redis** cache and shared rate-limit counters), managed with **pnpm**
- **Frontend:** React + TypeScript (Vite)
- **Interoperability:** each screening exports as a **FHIR R4** Bundle (RiskAssessment + LOINC-coded Observations)
- **Serverless option:** the same model on **AWS Lambda + API Gateway**, with results in **DynamoDB** and batch scoring through **SQS** (SAM template)
- **Tooling:** pytest and Vitest tests, GitHub Actions CI, Docker Compose

> Educational project, not a medical device. The score is not a diagnosis.

## How it works

```
React form ──▶ nginx ──▶ Fastify gateway (Node.js) ──▶ FastAPI ──▶ scikit-learn pipeline ──▶ score + top factors
                                        │
                                        └──▶ SQLite (screening history)
```

1. `ml/fetch_data.py` downloads eight NHANES tables (demographics, body measures, blood pressure, cholesterol, HDL, smoking, diabetes, medical conditions).
2. `ml/features.py` joins them on the participant id (`SEQN`) and recodes survey answers. For example, a diastolic reading of 0 is treated as missing, and "refused" or "don't know" heart disease answers are dropped because they can't be labelled.
3. The label is whether the person was ever told they had **coronary heart disease, angina, or a heart attack** (`MCQ160C/D/E`).
4. `ml/train.py` holds out a stratified 20% test set and trains:
   - **logistic regression** (median imputation → scaling → `class_weight="balanced"`), which is the served model
   - a **random forest** as a baseline, to check how much accuracy the simpler model gives up
5. The API returns a 0–100 score, a low/moderate/high band, and the **three answers that raised the score most**. For logistic regression, each feature adds `coefficient × scaled value` to the log-odds, so the explanation comes straight from the model.

### Design decisions

- **Recall over precision.** Only a small share of adults report heart disease. A screener that misses most of them is useless, so the classes are balanced during training and the model accepts more false positives in exchange.
- **The score is a ranking, not a probability.** Balanced class weights shift the scores upward, so the bands are relative risk levels and the UI doesn't show the score as a percentage chance.
- **Explainable model first.** The random forest is kept only as a baseline. If it clearly outperformed logistic regression, that would be the signal to switch and explain it another way (e.g. SHAP).
- **Validation at the API boundary.** Pydantic rejects impossible values (a BMI of 250, or diastolic pressure above systolic) and unknown fields, before anything reaches the model.

## Results

Trained on **5,674 adults** from NHANES 2015–2016, of whom 7.3% reported coronary heart disease, angina, or a heart attack. Scores are on a stratified 20% held-out test set (1,135 people), with a 0.5 threshold:

| Model | ROC AUC | Recall | Precision |
| --- | --- | --- | --- |
| **Logistic regression (served)** | **0.845** | **0.819** | 0.202 |
| Random forest (baseline) | 0.851 | 0.747 | 0.215 |

The random forest's AUC is almost the same, so the explainable model loses essentially no ranking power and catches more of the people who have heart disease. Precision is low by design: at a 7% base rate, a screener tuned for recall flags many people who turn out to be fine. Flagged people are a group to follow up with, not people who are likely sick.

CI's `train` job retrains on the real data on every push and writes these metrics to the job summary and the `model` artifact.

## Run it

### With Docker

```bash
docker compose up --build
```

Open http://localhost:8080. The backend image downloads NHANES and trains the model while it builds.

### Locally

Backend (Python 3.11+):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m ml.fetch_data     # downloads NHANES 2015-2016 into ml/data/
python -m ml.train          # writes ml/artifacts/model.joblib + metrics.json
uvicorn app.main:create_app --factory --reload
```

Frontend (Node 20+), in another terminal:

```bash
cd frontend
npm install
npm run dev                 # http://localhost:5173, proxies /api to :8000
```

### Tests

```bash
cd backend && pytest        # features, training, API, FHIR export, Lambda handlers
cd frontend && npm test     # form, results, error messages
```

The backend tests never download NHANES. They generate small tables with the same columns and codes, where risk factors really do raise heart disease rates, so the tests can check that training finds a signal.

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Whether a model is loaded, plus its metrics |
| `POST` | `/api/screenings` | Score a profile and store it |
| `GET` | `/api/screenings?limit=20` | Recent screenings, newest first |
| `GET` | `/api/screenings/{id}/fhir` | The screening as a FHIR R4 Bundle (`application/fhir+json`) |
| `DELETE` | `/api/screenings/{id}` | Delete a screening |

Interactive docs: http://localhost:8000/docs

## Node.js gateway

`gateway/` is a small **Fastify** service (Node.js 22, TypeScript, pnpm) that sits between nginx and FastAPI. The browser never talks to the Python service directly.

What it does on each request:

- **Validates input with JSON Schema** (`src/schemas.ts`), using the same ranges as the pydantic model plus the two cross-field rules (diastolic < systolic, HDL < total cholesterol). Unknown fields are rejected, matching `extra="forbid"` (Fastify would silently strip them by default). Bad requests never reach the model.
- **Answers errors in FastAPI's shape** (`422 {"detail": [{"loc", "msg", "type"}]}`), so the React client's error formatting works unchanged.
- **Rate-limits screenings** per client IP (`@fastify/rate-limit`, 30/min by default). Behind nginx it trusts `X-Forwarded-For` (`TRUST_PROXY`); otherwise every user would share nginx's IP and one bucket.
- **Carries a request id** end to end: it reuses a well-formed incoming `x-request-id` or makes a UUID, sends it upstream, returns it, and logs it (pino JSON logs).
- **Maps upstream failures**: a timeout becomes `504`, an unreachable service `502`. Other upstream statuses (404, 204, FHIR content type) pass through unchanged.
- **Writes an audit row** per API call to **MySQL** (`mysql2`, table created on start-up): request id, route, status, latency and the risk band. The health answers are never copied there. The write happens after the response is queued, and a failed write is logged and doesn't fail the request.
- **Caches FHIR exports in Redis** (cache-aside, `src/cache.ts`). An export is built only from the stored screening, so it can't change while the screening exists. The first request goes to FastAPI and stores the response (status, content type, body) under `screener:gateway:cache:fhir:<id>` with a TTL (`SET … EX`). Later requests are answered from Redis (`x-cache: HIT`), from any gateway replica. Only `200` responses are cached, so a `404` for an id that doesn't exist yet is never stuck in the cache. A `DELETE` that returns `204`/`404` removes the entry, and the TTL bounds anything a concurrent read put back.
- **Shares rate-limit counters through Redis.** With `REDIS_URL` set, `@fastify/rate-limit` keeps its counters in Redis, so N replicas enforce one budget per client instead of N budgets.
- **Fails open when Redis is down.** The client is created with no offline queue and one retry per command, so a Redis error fails in milliseconds instead of hanging. A failed cache read or write is logged and the request goes to FastAPI. The rate limiter skips counting (`skipOnError`) rather than refusing every user. `/readyz` reports the cache under `optional`, and Redis being down doesn't make the gateway unready.
- `GET /api/gateway/stats?hours=24` reports totals by status class and band, plus p50/p95 latency. `GET /healthz` is liveness; `GET /readyz` checks the model service and the audit database.

| Env var | Default | Meaning |
|---|---|---|
| `UPSTREAM_URL` | `http://localhost:8000` | FastAPI base URL |
| `PORT` | `3000` | Listen port |
| `AUDIT_DB_URL` | unset (in-memory) | `mysql://user:pass@host:3306/db` |
| `SCREENINGS_PER_MINUTE` | `30` | Rate limit per client |
| `TRUST_PROXY` | unset | `true`, or the proxy's address/CIDR |
| `REDIS_URL` | unset (in-process cache and counters) | `redis://host:6379/0` |
| `FHIR_CACHE_TTL_SECONDS` | `300` | How long a cached FHIR export is kept |

```bash
cd gateway
corepack enable          # provides the pinned pnpm version
pnpm install
pnpm dev                 # tsx watch, needs the API on :8000
pnpm test                # Vitest; add TEST_MYSQL_URL / TEST_REDIS_URL to run the MySQL / Redis tests too
```

Tests (`gateway/test`): 21 Vitest cases that use `fastify.inject` against a fake upstream (validation, 422 shape, rate limiting with and without a proxy, request ids, 502/504, pass-through, audit content, stats). 7 cover the cache with the in-memory backend (hit/miss, one entry per id, errors not cached, invalidation on delete, TTL expiry with an injected clock, audit of hits, failing open). 4 run against a real MySQL 8.4 and 5 against a real Redis 7.4 (CI starts both as service containers). The Redis tests run two gateway instances on one Redis: a shared rate-limit budget, a cache hit on the replica that didn't fill it, the TTL and delete, a corrupt entry treated as a miss, and the gateway still serving after its Redis connection drops. They use `?allowPublicKeyRetrieval=true` because that local container has no TLS; a real deployment should connect over TLS instead.

## FHIR export

`GET /api/screenings/{id}/fhir` (also a link under each result in the UI) returns a FHIR R4 `collection` Bundle that an EHR can read without knowing this app:

- a **RiskAssessment** with the score (`probabilityDecimal`), the band coded with HL7's `risk-probability` system, the method, and `basis` references to every input
- one **Observation** per measurement, coded with **LOINC** and **UCUM** units: age `30525-0`, BMI `39156-5`, systolic `8480-6` / diastolic `8462-4` blood pressure, total cholesterol `2093-3`, HDL `2085-9`, smoking status `72166-2` (SNOMED `77176002` for current smokers), plus self-reported diabetes
- an anonymous **Patient** (gender only, no name or identifiers) as the required subject

The tests validate every exported bundle with the `fhir.resources` R4B models.

## Serverless deployment (AWS)

`backend/serverless/` runs the same model and validation code as a serverless API:

```
API Gateway (HTTP API)
  POST /screenings      -> Lambda -> score -> DynamoDB
  GET  /screenings/{id} -> Lambda -> DynamoDB
  POST /batches         -> Lambda -> SQS (up to 100 profiles, validated first)
                                      |
                           SQS -> worker Lambda -> score each -> DynamoDB (batch_id GSI)
                                      |  failed messages retried, then dead-letter queue
  GET  /batches/{id}    -> Lambda -> DynamoDB query on batch_id
```

- **Container-image Lambdas.** scikit-learn and pandas exceed the 250 MB zip limit, so all functions share one image (`serverless/Dockerfile`, which trains the model at build time) and each picks its handler with `ImageConfig.Command`.
- **Partial batch failures.** The worker returns `batchItemFailures`, so SQS retries only the bad messages, and the DLQ catches anything that fails three times.
- **Least-privilege IAM.** Each function gets only the DynamoDB read/write or SQS send policy it needs.
- **Tested without an AWS account.** `tests/test_serverless.py` runs every handler against moto's mocked DynamoDB and SQS, including the queue-to-worker hand-off. CI also lints the template with `cfn-lint` and builds the Lambda image.

Deploy it with the AWS SAM CLI:

```bash
cd backend/serverless
sam build
sam deploy --guided      # prints ApiUrl when done
```

## Limitations and next steps

- Heart disease is **self-reported** in NHANES, and the data is cross-sectional: people already diagnosed may have changed their habits or started medication, which weakens some associations.
- NHANES uses **survey weights** to represent the US population. This model is trained unweighted, so its metrics describe the sample, not the population.
- Next steps: calibrate the scores (e.g. `CalibratedClassifierCV`) so they can be shown as probabilities, check performance separately for men and women, and add authentication so history is per user instead of shared.

## Data

National Center for Health Statistics, National Health and Nutrition Examination Survey (NHANES) 2015–2016. Public-use data files from the CDC.
