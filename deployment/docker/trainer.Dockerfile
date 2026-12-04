FROM python:3.11-slim AS builder
WORKDIR /app
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements-serving.txt requirements-training.txt ./
RUN pip install --no-cache-dir torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-training.txt && pip uninstall -y setuptools

FROM python:3.11-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    git libzstd1 libssl3t64 openssl openssl-provider-legacy \
    && rm -rf /var/lib/apt/lists/* && python -m pip uninstall -y setuptools \
    && groupadd -g 10001 app && useradd -u 10001 -g app -m app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 credit_scoring ./credit_scoring
COPY --chown=10001:10001 scripts ./scripts
COPY --chown=10001:10001 .dvc ./.dvc
COPY --chown=10001:10001 dvc.yaml params.yaml requirements.txt requirements-serving.txt requirements-training.txt ./
RUN chown 10001:10001 /app
USER 10001:10001
CMD ["python", "-m", "credit_scoring.lifecycle", "retrain"]
