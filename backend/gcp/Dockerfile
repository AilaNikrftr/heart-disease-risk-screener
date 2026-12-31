# Cloud Run image for the batch worker. Build from backend/:
#   docker build -f gcp/Dockerfile -t screener-batch .
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt requirements-gcp.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-gcp.txt

COPY app ./app
COPY ml ./ml
COPY gcp ./gcp

# Same as the API image: train on NHANES at build time so the worker starts with a model.
RUN python -m ml.fetch_data && python -m ml.train && rm -rf ml/data

# Cloud Run sends traffic to $PORT (8080 by default).
CMD exec uvicorn gcp.push_app:create_push_app --factory --host 0.0.0.0 --port ${PORT:-8080}
