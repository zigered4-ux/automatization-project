FROM apache/airflow:slim-3.4.0-python3.12
USER root
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
USER airflow
RUN pip install --no-cache-dir "apache-airflow==3.4.0" apache-airflow-providers-cncf-kubernetes apache-airflow-providers-postgres apache-airflow-providers-fab --constraint "${HOME}/constraints.txt"
RUN pip install --no-cache-dir dnspython==2.9.2 && pip check
COPY scripts/orchestration/retraining_dag.py /opt/airflow/dags/retraining_dag.py
