FROM python:3.11-slim AS builder
WORKDIR /app
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements-serving.txt .
RUN pip install --no-cache-dir -r requirements-serving.txt && pip uninstall -y setuptools

FROM python:3.11-slim AS artifacts
WORKDIR /app
COPY models/serving ./models/serving
RUN find ./models -type f ! -name '*.onnx' ! -name 'metadata.json' ! -name 'manifest.json' -delete

FROM python:3.11-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends --only-upgrade \
    libzstd1 libssl3t64 openssl openssl-provider-legacy \
    && rm -rf /var/lib/apt/lists/* && python -m pip uninstall -y setuptools
WORKDIR /app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REGISTRY_URI=/app/models/serving
COPY --from=builder /opt/venv /opt/venv
COPY credit_scoring ./credit_scoring
COPY --from=artifacts /app/models/serving ./models/serving
RUN groupadd -g 10001 app && useradd -u 10001 -g app -M app
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "credit_scoring.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
