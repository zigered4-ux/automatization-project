from datetime import timedelta

import pendulum
from airflow.sdk import DAG
from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from kubernetes.client import models as k8s

with DAG(
    dag_id="credit_scoring_retraining",
    schedule="0 2 * * *",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": "ml-team", "retries": 1, "retry_delay": timedelta(minutes=5)},
    tags=["credit", "mlops"],
) as dag:
    retrain = KubernetesPodOperator(
        task_id="monitor_train_validate_publish",
        name="credit-retraining",
        namespace="credit",
        image="{{ var.value.credit_trainer_image }}",
        cmds=["python", "-m", "credit_scoring.lifecycle", "retrain"],
        env_from=[
            k8s.V1EnvFromSource(config_map_ref=k8s.V1ConfigMapEnvSource(name="credit-settings")),
            k8s.V1EnvFromSource(config_map_ref=k8s.V1ConfigMapEnvSource(name="credit-runtime")),
            k8s.V1EnvFromSource(secret_ref=k8s.V1SecretEnvSource(name="credit-training-secret")),
        ],
        service_account_name="credit-job",
        image_pull_secrets=[k8s.V1LocalObjectReference(name="regcred")],
        node_selector={"workload": "cpu"},
        security_context=k8s.V1PodSecurityContext(run_as_non_root=True, run_as_user=10001, run_as_group=10001),
        container_resources=k8s.V1ResourceRequirements(requests={"cpu": "1", "memory": "1Gi"},
                                                       limits={"cpu": "2", "memory": "3Gi"}),
        get_logs=True,
        in_cluster=True,
        on_finish_action="delete_pod",
        startup_timeout_seconds=600,
        execution_timeout=timedelta(hours=2),
    )
