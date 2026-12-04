# Запуск, развёртывание и эксплуатация

## Локальное Python-окружение

Используйте Python 3.11 на Linux, macOS или WSL2. Из корня репозитория выполните следующие команды.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

На Linux для CPU установите соответствующую сборку PyTorch.

```bash
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-training.txt
```

На macOS выполните `python -m pip install -r requirements.txt`.

## Повтор локальной проверки

Из корня репозитория, с активным Python-окружением и Docker Desktop:

```bash
dvc repro
python -m credit_scoring.export --registry models/serving --validate-only --test data/processed/test.csv
python -m pytest -q
test -f runtime/registry/manifest.json || python -m credit_scoring.lifecycle bootstrap --registry models/serving
export API_KEY=demo-key
docker compose up --build -d credit-api frontend
bash scripts/ci/smoke.sh http://127.0.0.1:8000
python -m scripts.load_test --url http://127.0.0.1:8000/api/predict
```

Compose использует файловый реестр `runtime/`. API перечитывает manifest каждые 60 секунд. Для проверки отказа используйте отдельный URI реестра, чтобы не менять действующие версии приложения. Для запуска локального ONNX API напрямую используйте `make serve`, метрики доступны на `http://127.0.0.1:8000/metrics`.

При ручной загрузке официального XLS воспроизведите этапы подготовки, обучения и экспорта.

```bash
python -m credit_scoring.data --source uci --input /path/to/default-credit-card.xls
python -m credit_scoring.train
python -m credit_scoring.export --output-registry models/serving --test data/processed/test.csv
python -m credit_scoring.benchmark --model models/serving/versions/v1
```

### Локальные задачи мониторинга и обучения

```bash
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
docker compose --profile jobs run --rm trainer python -m credit_scoring.drift
python -m credit_scoring.lifecycle experiment --percent 0
docker compose --profile jobs run --rm trainer python -m credit_scoring.lifecycle retrain --min-new-rows 100
```

Активация эксперимента описана в [разделе A/B](#ab-и-переобучение).

### Smoke-тест без сети

При установленных Python-зависимостях выполните `make offline`, затем `make offline-serve`. В другом терминале запустите проверки.

```bash
bash scripts/ci/smoke.sh
python -m scripts.load_test --data work/offline/data/test.csv
python -m credit_scoring.lifecycle --storage work/offline/runtime bootstrap \
  --data work/offline/data --registry work/offline/registry --allow-native
python -m credit_scoring.drift --storage work/offline/runtime --engine torch --skip-evidently
```

### DVC в trainer

Для отдельной проверки DVC внутри trainer без bind mounts соберите образ и запустите его с Git-репозиторием в `/app`:

```bash
docker build -f deployment/docker/trainer.Dockerfile -t credit-trainer:local .
docker run --rm credit-trainer:local sh -ec 'git init -q && dvc repro && dvc status'
```

Чтобы выполнить DVC в контейнере с рабочей копией, смонтируйте репозиторий.

```bash
docker compose --profile jobs run --rm -v "$PWD:/workspace" -w /workspace trainer dvc repro
docker compose --profile jobs run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
  -v "$PWD:/workspace" -w /workspace trainer dvc pull
```

Команда `dvc pull` использует настроенный remote. Для Yandex Object Storage задайте endpoint и credentials через переменные окружения, затем выполните `dvc push`.

```bash
dvc remote add -d cloud s3://YOUR_ARTIFACT_BUCKET/dvc
dvc remote modify cloud endpointurl https://storage.yandexcloud.net
dvc push
```

DVC хранит артефакты воспроизводимого pipeline. Реестр онлайн-версий хранится отдельно. [Формат реестра](ARCHITECTURE.md#object-storage)

### Локальная проверка инфраструктуры

Для проверки IaC из каталога `infrastructure`:

```bash
terraform fmt -check -recursive
for dir in bootstrap environments/{staging,production} modules/{network,kubernetes,storage,monitoring}; do
  terraform -chdir="$dir" init -backend=false -input=false
  terraform -chdir="$dir" validate
done
```

Для проверки манифестов создайте namespace `credit` в локальном кластере. Подставьте его kubeconfig явно и проверьте оба overlay:

```bash
for overlay in staging production; do
  kubectl kustomize "deployment/kubernetes/overlays/$overlay" |
    kubectl apply --dry-run=server --validate=strict -f -
done
```

После запуска monitoring Helm stack проверяйте `bash scripts/ci/monitor.sh`, API Prometheus, Grafana и Loki. Перед откатом сравните `kubectl -n credit rollout history deploy/credit-api` и активные версии образа. Для отмены последнего rollout используйте `kubectl -n credit rollout undo deploy/credit-api`, затем дождитесь `rollout status` и повторите smoke.

## A/B и переобучение

При запуске переобучения доля challenger должна быть 0%. После проверки качества опубликованного кандидата долю можно поднять до 10%, затем до 50% для A/B. Команда оценки принимает CSV с колонками `request_id,arm,version,probability,target`. Фактические исходы добавляются через внешний join. Перед promotion проверьте метрики, состав выборки и fairness.

```bash
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 10
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 50
python -m credit_scoring.ab_test --input /path/to/labeled_predictions.csv
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" promote --version v2
```

Для остановки эксперимента выполните `python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 0`. Для локального реестра укажите `STORAGE_URI=runtime`.

## Развёртывание в Yandex Cloud

Для облачного запуска понадобятся Terraform 1.6.3 или новее, kubectl, Helm и YC CLI. Проверьте стоимость ресурсов перед применением плана. [Статус проверки облачного стенда](VALIDATION.md)

### Terraform

В Yandex Cloud создайте folder и service account/authorized key для Terraform, задайте `YC_TOKEN` или `YC_SERVICE_ACCOUNT_KEY_FILE`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` для доступа к Object Storage. State account должен иметь право на создание bucket и запись state; cluster provisioning account — права на VPC, IAM, K8s, KMS, storage, logging. При реальной эксплуатации разделите эти роли и scope до конкретного folder/bucket.

```bash
cd infrastructure/bootstrap
terraform init
terraform apply -var='cloud_id=YOUR_CLOUD_ID' -var='folder_id=YOUR_FOLDER_ID' -var='state_bucket=YOUR_UNIQUE_STATE_BUCKET'
cd ../environments/staging
cp terraform.tfvars.example terraform.tfvars
cp backend.hcl.example backend.hcl
# Заполнить cloud_id, folder_id, уникальный bucket, admin/client CIDR, доступную версию K8s и state bucket.
terraform init -backend-config=backend.hcl
terraform validate
terraform plan -out=staging.tfplan
terraform apply staging.tfplan
terraform output
```

Аналогично `infrastructure/environments/production`, отдельный state key, bucket и сеть. Production использует три зоны, staging одну. Включение GPU: `gpu_enabled = true`, выбрать поддерживаемые platform/zone и квоты; один GPU-инстанс может быть дорогим. Удалять его после замеров. Сверьте допустимые версии `yc managed-kubernetes list-versions`; пример `1.34` — параметр, не обещание доступности в вашем folder. State bucket приватный и versioned, не храните ключи в `.tfvars`. Не выполняйте несколько `terraform apply` одновременно (remote backend настроен без distributed locking). Доступ к master ограничен `admin_cidrs`; к NodePort — `client_cidrs`. GPU не нужен для постоянного API.

Получить kubeconfig:

```bash
yc managed-kubernetes cluster get-credentials --id YOUR_CLUSTER_ID --external --force
kubectl get nodes -o wide
```

### Доставка и мониторинг

Выполните отдельно для staging и production с соответствующим kubeconfig. Из корня проекта экспортируйте `STORAGE_URI=s3://YOUR_ARTIFACT_BUCKET/credit`, `INGRESS_HOST=credit.example.org`. Подготовьте домен/DNS, TLS-сертификат и соответствующие ключи. Используйте отдельные S3 credentials на чтение для API и на чтение/запись для job. Сначала заполните реестр проверенными артефактами с `dvc repro` (или из GitHub Actions artifact):

```bash
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" bootstrap --registry models/serving
```

Создайте секреты из переменных окружения (не сохраняйте реальные значения в git):

```bash
# Переменные API_KEY, READ_ACCESS_KEY_ID, READ_SECRET_ACCESS_KEY,
# WRITE_ACCESS_KEY_ID, WRITE_SECRET_ACCESS_KEY, GHCR_USER, GHCR_TOKEN,
# TLS_CERT (путь), TLS_KEY (путь) должны быть заданы.
bash scripts/ci/bootstrap-secrets.sh
# Секрет GRAFANA_ADMIN_PASSWORD обязателен; ALERT_WEBHOOK_URL опционален.
bash deployment/monitoring/install.sh
```

Helm устанавливает Prometheus Operator, Grafana, Alertmanager, Loki, Alloy и Traefik; Pushgateway и rules создаются манифестами. Если chart version недоступна, выбрать совместимую через `helm search repo ... --versions` и переопределить `PROM_CHART_VERSION`, `LOKI_CHART_VERSION`, `ALLOY_CHART_VERSION`, `TRAEFIK_CHART_VERSION`. Укажите DNS на внешний IP LoadBalancer `kubectl -n ingress-system get svc`. Проверьте, что Metrics API доступен (`kubectl top nodes`); при необходимости включите metrics-server в Managed Kubernetes. Для нагрузки необходим доступ из сети `client_cidrs`. В учебной конфигурации Loki работает SingleBinary, с локальным PVC, не HA. Для реального production применяются распределенный Loki и object storage, HA Prometheus/Alertmanager, внешняя БД Airflow.

Сборка и публикация образов (или используйте готовые image refs из CI):

```bash
export API_IMAGE=ghcr.io/YOUR_ORG/YOUR_REPO-api:YOUR_COMMIT_SHA
export FRONTEND_IMAGE=ghcr.io/YOUR_ORG/YOUR_REPO-frontend:YOUR_COMMIT_SHA
export TRAINER_IMAGE=ghcr.io/YOUR_ORG/YOUR_REPO-trainer:YOUR_COMMIT_SHA
# Залогиниться в GHCR с docker login перед push.
docker build -f deployment/docker/backend.Dockerfile -t "$API_IMAGE" .
docker build -f deployment/docker/frontend.Dockerfile -t "$FRONTEND_IMAGE" .
docker build -f deployment/docker/trainer.Dockerfile -t "$TRAINER_IMAGE" .
for image in "$API_IMAGE" "$FRONTEND_IMAGE" "$TRAINER_IMAGE"; do docker push "$image"; done
CHECK_MONITORING=1 bash scripts/ci/deploy.sh staging
```

Для production — `bash scripts/ci/deploy.sh production` с соответствующим контекстом. Не передавайте запросы с реальными банковскими данными в учебное окружение. По умолчанию API использует заданный ключ, ingress только HTTPS; для коммерческой эксплуатации необходимы IAM/mTLS, WAF, аудит доступа и утвержденная политика ПДн.

### CI/CD

PR в `main` запускает тесты, Terraform validate, рендер Kustomize, DVC pipeline, сборку, smoke и сканирование. Успешная проверка `main` публикует образы в GHCR с тегом SHA коммита. Для облачного деплоя используется ручной запуск workflow с `deploy_cloud=true`. Production запускается после успешного staging. [Успешный прогон GitHub Actions](https://github.com/zigered4-ux/automatization-project/actions/runs/47391082876) · [Образы и дайджесты GHCR](../reports/github_actions.json)

Настройки репозитория:

- `ENABLE_DEPLOY=true` и ручной параметр `deploy_cloud=true` требуются для облачного деплоя. Публикация DVC в настроенный удалённый backend также требует ручного запуска с `deploy_cloud=true`.
- Для каждого environment variables `STORAGE_URI`, `INGRESS_HOST`; secrets `KUBECONFIG_B64` (base64 kubeconfig с ограниченными правами), `API_KEY`.
- Self-hosted runner с label `credit-deploy`, доступом к API cluster из `admin_cidrs`, kubectl, curl, python3. Не запускайте непроверенный PR на этом runner. Если kubeconfig использует `yc` exec auth, runner должен иметь YC CLI и подходящую авторизацию; предпочтительны краткоживущие credentials.
- Опционально repo variable `DVC_REMOTE_URL`; secrets `DVC_ACCESS_KEY_ID`, `DVC_SECRET_ACCESS_KEY`.

Trivy блокирует секреты и исправимые HIGH/CRITICAL уязвимости runtime образов; IaC misconfig report сохраняется как artifact для ручной оценки. Перед production устраните результаты сканирования, обновив совместимые пакеты/образы. При ошибке rollout, smoke или проверки Prometheus скрипт возвращает предыдущие образы API, frontend и CronJob, если они уже были развёрнуты. Ошибка staging блокирует запуск production. CI не переключает model registry, для этого используйте [операции с моделью](#ab-и-переобучение).

### Airflow

`credit_scoring_retraining` запускается в 02:00 UTC ежедневно; CronJob мониторинга каждые 6 часов. DAG запускает trainer pod в namespace credit и использует Object Storage. До установки убедитесь, что `credit-runtime`, `credit-settings`, `credit-training-secret` и `credit-job` существуют.

```bash
export AIRFLOW_IMAGE=ghcr.io/YOUR_ORG/YOUR_REPO-airflow:YOUR_COMMIT_SHA
docker build -f deployment/docker/airflow.Dockerfile -t "$AIRFLOW_IMAGE" .
docker push "$AIRFLOW_IMAGE"
kubectl create namespace airflow --dry-run=client -o yaml | kubectl apply -f -
kubectl -n airflow create secret docker-registry regcred --docker-server=ghcr.io \
  --docker-username="$GHCR_USER" --docker-password="$GHCR_TOKEN"
helm repo add apache-airflow https://airflow.apache.org
helm repo update
kubectl apply -f deployment/kubernetes/airflow-rbac.yaml
helm upgrade --install airflow apache-airflow/airflow --version 1.22.0 -n airflow \
  -f deployment/kubernetes/airflow-values.yaml \
  --set defaultAirflowRepository="${AIRFLOW_IMAGE%:*}" \
  --set defaultAirflowTag="${AIRFLOW_IMAGE##*:}" \
  --set registry.secretName=regcred \
  --set-string 'env[0].name=AIRFLOW_VAR_CREDIT_TRAINER_IMAGE' \
  --set-string "env[0].value=$TRAINER_IMAGE" --timeout 20m
kubectl -n airflow rollout status statefulset/airflow-scheduler --timeout=10m
kubectl -n airflow rollout status deployment/airflow-dag-processor --timeout=10m
```

Chart 1.22.0 требует Helm 3.19 или новее. Миграция базы выполняется через Helm hook. Готовность scheduler и DAG processor проверяется после завершения hook. Перед применением проверьте `helm show values apache-airflow/airflow` и `helm template`. При обновлении trainer image обновите Airflow variable через Helm или интерфейс Airflow. Проверить регистрацию DAG можно через `kubectl -n airflow exec statefulset/airflow-scheduler -c scheduler -- airflow dags list`, а включить расписание через интерфейс Airflow. Для production используйте внешнюю PostgreSQL, secrets backend и долговременное хранение логов Airflow. [Документация Helm hooks](https://helm.sh/docs/topics/charts_hooks/) · [Airflow Helm chart 1.22.0](https://airflow.apache.org/docs/helm-chart/stable/release_notes.html)

### Справочники

- [Remote state в Yandex Object Storage](https://yandex.cloud/en/docs/terraform/tutorials/terraform-state-storage)
- [Security groups Managed Kubernetes](https://yandex.cloud/en/docs/managed-kubernetes/operations/connect/security-groups)
- [Ресурс кластера в Terraform](https://yandex.cloud/en/docs/terraform/resources/kubernetes_cluster)
- [Ресурс группы узлов в Terraform](https://yandex.cloud/en/docs/terraform/resources/kubernetes_node_group)

## Эксплуатация

### API

**Сигналы:** CreditApiUnavailable, CreditApiErrorRate (>5% 5xx), CreditApiErrorsInLogs, CreditPodRestart.

1. В Alertmanager/Grafana подтвердить длительность и проверить долю ошибок/период последнего релиза. `kubectl -n credit get pods -o wide`, `kubectl -n credit describe deploy credit-api`.
2. `kubectl -n credit logs -l app=credit-api --tail=100 --all-containers=true` или Loki `{namespace="credit",container="api"}`. Не выгружать реальные запросы/секреты. Проверить readiness, OOM, image pull, доступ S3 и schema.
3. При проблеме новой версии `kubectl -n credit rollout undo deployment/credit-api`, затем `kubectl -n credit rollout status deployment/credit-api --timeout=300s`. При ошибке frontend — отдельно `rollout undo deployment/credit-frontend`. CI сам откатывает образы при проблеме smoke/rollout.
4. Запустить `scripts/ci/smoke.sh` через port-forward и `scripts/ci/monitor.sh`, убедиться что RPS восстановлен, 5xx ниже порога. Зафиксировать время, версию, причину, влияние и корректирующее действие.

### Latency

**Сигнал:** CreditApiLatency: p95 >250 ms 5 минут.

Проверить RPS, CPU throttling, requests/limits, количество ready replicas и HPA (`kubectl -n credit get hpa`, `kubectl top pods -n credit`), storage failures. Убедиться, что ONNX engine активен, `MODEL_THREADS=1` и число workers равно 1. При устойчивой перегрузке увеличить min/max replicas после проверки node capacity, провести benchmark. Не увеличивать GPU автоматически для маленькой MLP. Проверить уменьшение p95 и отсутствие роста 5xx.

### Registry

**Сигнал:** CreditRegistryRefreshFailure. Прежняя модель продолжает обслуживать запросы, если ошибка возникла после успешного startup.

Проверить `registry/manifest.json`, доступ S3 credentials и наличие обоих `versions/<version>` artifacts/metadata. Не перезаписывать опубликованные файлы. Если проблема challenger, `python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 0`; при повреждении его артефактов восстановить предыдущую версию manifest из versioned S3 после остановки DAG. Если champion деградировал, согласовать возврат предыдущей версии и `promote --version <previous>`. Подождать до 60 секунд для refresh и проверить версию API. При cold start без storage сервис не готов: восстановить доступ, не подменять неизвестной моделью.

### Drift

**Сигналы:** CreditDataDrift, CreditPerformanceDecay, CreditConceptDriftSignal, CreditLabelsUnavailable, CreditDriftReportStale.

1. Проверить время загрузки current snapshot, хэш, схему, sample size, наличие labels и зрелость дефолтов. `kubectl -n credit get cronjob,job`, `kubectl -n credit logs job/<job>`; Airflow task log.
2. Открыть `reports/data_drift.html` и `reports/drift_summary.json` в storage. Сопоставить с изменением продукта/популяции. Data drift не означает ухудшение. Отсутствие labels не означает отсутствие деградации.
3. При ошибке job исправить источник/credentials и создать разовый запуск: `kubectl -n credit create job --from=cronjob/credit-drift credit-drift-manual-$(date +%s)`.
4. При подтвержденной деградации и зрелых labels запустить Airflow DAG. Посмотреть отчет `reports/retraining/<version>.json`. Если rejected, разбирать качество, не переключать автоматически.
5. Если accepted, провести A/B на согласованной выборке, проверку калибровки/fairness и бизнес-метрик. Продвижение — после ручного решения. При ухудшении отключить challenger (`experiment --percent 0`).

### Проверка мониторинга

Проверить `kubectl -n monitoring get pods,servicemonitor,prometheusrule`. Prometheus query `up{namespace="credit",service="credit-api"}`. Loki запрос `{namespace="credit"}`. Проверить наличие `push_time_seconds{job="credit-drift"}` после job. Если webhook настроен, проверить тестовый алерт в согласованном канале; без webhook алерты доступны в Alertmanager UI. После устранения инцидента убедиться, что alert resolved.

В отдельных терминалах можно открыть Grafana и Alertmanager через port-forward.

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093
```

Grafana доступна на `http://127.0.0.1:3000`. Для входа используйте пользователя `admin` и заданный `GRAFANA_ADMIN_PASSWORD`.
