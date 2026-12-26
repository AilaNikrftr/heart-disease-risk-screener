# Heart Disease Risk Screener

[![CI](https://github.com/AilaNikrftr/heart-disease-risk-screener/actions/workflows/ci.yml/badge.svg)](https://github.com/AilaNikrftr/heart-disease-risk-screener/actions/workflows/ci.yml)

A full-stack web app that screens adults for coronary heart disease risk from nine routine measurements: age, sex, BMI, blood pressure, cholesterol, smoking and diabetes.

- **Model:** scikit-learn logistic regression trained on the CDC's **NHANES 2015–2016** survey (adults 20+)
- **API:** FastAPI, with screenings stored in SQLite
- **Frontend:** React + TypeScript (Vite)
- **Interoperability:** each screening exports as a **FHIR R4** Bundle (RiskAssessment + LOINC-coded Observations)
- **Serverless option:** the same model on **AWS Lambda + API Gateway**, with results in **DynamoDB** and batch scoring through **SQS** (SAM template)
- **Tooling:** pytest and Vitest tests, GitHub Actions CI, Docker Compose

> Educational project, not a medical device. The score is not a diagnosis.

## How it works

```
React form ──POST /api/screenings──▶ FastAPI ──▶ scikit-learn pipeline ──▶ score + top factors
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

## API testing and load testing

`loadtest/` holds two kinds of tests that run against a live API (CI job `api-tests`, using the model trained in the `train` job).

**Postman collections, run with Newman** (`loadtest/postman/`):
- `screener.postman_collection.json` walks a screening through its lifecycle: health check, create (checked against a JSON Schema, and `flagged` must agree with the score), a lower-risk screening must score lower, list (newest first, `limit` enforced), FHIR export (Bundle with one RiskAssessment, one Patient and 8 Observations), delete, then 404s once it is gone.
- `validation.postman_collection.json` is data-driven: one iteration per row of `validation_cases.json` (boundary values such as age 20/100, a BMI typo of 250, diastolic equal to systolic, wrong types, a missing field, an unknown field). Each row says the expected status and which field the 422 must point at.

```bash
cd loadtest/postman
npx newman@6 run screener.postman_collection.json -e local.postman_environment.json
npx newman@6 run validation.postman_collection.json -e local.postman_environment.json -d validation_cases.json
```

**Locust load and stress tests** (`loadtest/locustfile.py`): simulated users submit screenings (weight 6), list them, export FHIR, send invalid bodies (which must get 422), delete, and check health. Every response is checked, not just the status code.
- *Load test:* a steady user count. When the run ends, `slo.py` fails it (exit code 1) if p95 latency is above `SLO_P95_MS` (500 ms), the failure ratio is above `SLO_MAX_FAIL_RATIO` (1%), or too few requests were made.
- *Stress test* (`LOAD_PROFILE=stress`): a step shape adds `STEP_USERS` users every `STEP_SECONDS` up to `MAX_USERS`. `report.py` turns Locust's CSV history into a table of requests/s, p95 and worst p99 per step, and names the highest step that still met the latency target with no failures. CI writes that table to the job summary; the stress run reports and never fails the build.

```bash
pip install -r loadtest/requirements.txt
cd loadtest
locust -f locustfile.py --headless -H http://localhost:8000 -u 20 -r 10 -t 45s
LOAD_PROFILE=stress STEP_USERS=25 STEP_SECONDS=15 MAX_USERS=100 \
  locust -f locustfile.py --headless -H http://localhost:8000 --csv results/stress
python report.py results/stress_stats_history.csv
python -m pytest   # unit tests for the payload generator, SLO check and report
```

On a laptop (one uvicorn worker, SQLite), 20 users gave about 30 requests/s with p95 under 60 ms. In the stress run, p95 stayed under 200 ms up to 100 users (about 110 requests/s), but the worst p99 window reached several seconds at 100 users. Each POST and DELETE writes to SQLite, which allows one writer at a time, so requests queue for the write lock. Postgres or MySQL (see the MySQL branch) and more workers would be the next step.

## Limitations and next steps

- Heart disease is **self-reported** in NHANES, and the data is cross-sectional: people already diagnosed may have changed their habits or started medication, which weakens some associations.
- NHANES uses **survey weights** to represent the US population. This model is trained unweighted, so its metrics describe the sample, not the population.
- Next steps: calibrate the scores (e.g. `CalibratedClassifierCV`) so they can be shown as probabilities, check performance separately for men and women, and add authentication so history is per user instead of shared.

## Data

National Center for Health Statistics, National Health and Nutrition Examination Survey (NHANES) 2015–2016. Public-use data files from the CDC.
