FROM pytorch/pytorch:2.10.0-cuda12.8-cudnn9-runtime
WORKDIR /app
COPY requirements-serving.txt requirements-training.txt ./
RUN pip install --no-cache-dir -r requirements-training.txt && pip uninstall -y onnxruntime && pip install --no-cache-dir onnxruntime-gpu==1.20.1
COPY credit_scoring ./credit_scoring
COPY models/serving ./models/serving
COPY data/processed/test.csv ./data/processed/test.csv
RUN groupadd -g 10001 app && useradd -u 10001 -g app -M app && mkdir -p reports && chown 10001:10001 reports
ENV LD_LIBRARY_PATH=/opt/conda/lib:$LD_LIBRARY_PATH HOME=/tmp
USER 10001:10001
CMD ["python", "-m", "credit_scoring.benchmark", "--model", "models/serving/versions/v1", "--instance", "gpu-node"]
