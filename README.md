# Промышленное развертывание кредитной скоринговой системы с полным MLOps-циклом

Учебный итоговый проект по дисциплине «Автоматизация процессов доставки и развертывания моделей машинного обучения».

**Цель:** реализовать воспроизводимый цикл от обучения нейронной сети до доставки модели, эксплуатации, мониторинга качества и контролируемого переобучения. Для обучения по умолчанию используется UCI Default of Credit Card Clients (30 000 объектов, 23 признака). Отдельно предусмотрен синтетический режим для проверки кода без доступа к UCI.

## 1. Архитектура

```mermaid
flowchart LR
    UCI[UCI / новые размеченные данные] --> DVC[DVC: подготовка и версии]
    DVC --> NN[PyTorch MLP]
    NN --> ONNX[ONNX FP32 / INT8]
    ONNX --> Gate[Проверка качества]
    Gate --> S3[Object Storage: реестр]
    Browser[Frontend] --> Ingress[Traefik TLS]
    Ingress --> API[FastAPI / ONNX Runtime]
    S3 --> API
    API --> Prom[Prometheus]
    API --> Loki[Alloy / Loki]
    Prom --> Grafana[Grafana]
    Loki --> Grafana
    S3 --> Drift[Evidently / PSI / качество]
    Drift --> Prom
    Drift --> Airflow[Airflow: проверка триггеров]
    Airflow --> Candidate[Обучение и quality gate]
    Candidate --> S3
    Prom --> Alerts[Alertmanager]
    Loki --> Alerts
```

Архитектура рассчитана на Yandex Cloud: отдельные staging/production кластеры, VPC, Managed Kubernetes, Object Storage и Cloud Logging для control plane. API масштабируется на CPU; отдельный GPU node group создается по требованию. Для модели небольшой размер сети делает CPU разумной стартовой конфигурацией, а выбор подтверждается сравнительным benchmark на целевых инстансах.

## 2. Соответствие заданию

| Этап | Реализация |
|---|---|
| 1. Подготовка модели | `credit_scoring/{data,model,train,export,benchmark}.py`: MLP, FP32 ONNX, динамическая INT8 quantization, валидация численной эквивалентности, CPU/GPU benchmark |
| 2. IaC | `infrastructure/`: VPC, NAT, subnets, security groups, Managed K8s, CPU/GPU группы, S3, KMS, Cloud Logging, remote state |
| 3. Docker и K8s | `deployment/docker/`, `deployment/kubernetes/`: отдельные multi-stage образы, DVC в trainer, ConfigMap, Secret, Service, Ingress TLS, HPA, PDB, NetworkPolicy, rolling update |
| 4. CI/CD | `.github/workflows/ci-cd.yml`: тесты, DVC, сборка, smoke, Trivy, GHCR, staging/production, контроль Prometheus, rollback образов |
| 5. Observability | `deployment/monitoring/`: Prometheus, Grafana, Loki, Alloy, Pushgateway, правила метрик и логов, Alertmanager |
| 6. Дрифт и модели | `credit_scoring/{drift,serving,ab_test,lifecycle}.py`: Evidently, PSI, деградация, proxy concept drift, версионирование, детерминированное A/B, оценка эксперимента |
| 7. Переобучение | `scripts/orchestration/retraining_dag.py`: ежедневный DAG, условное обучение, защита от повтора, quality gate, публикация кандидата; HPA и cluster autoscaler |
| 8. Документация | README, `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/BENCHMARK.md`, `docs/VALIDATION.md` |

Не реализованы необязательные Blue-Green/Istio, Seldon, shadow deployment, георепликация и Redis. A/B модели заменяет необходимость отдельного сервиса распределения model traffic. Rollback приложения реализован через предыдущий образ; откат модели выполняется отдельной командой promotion или отключением challenger.

## 3. Быстрый запуск

Рекомендуется Linux/macOS, Python 3.11, Git, Docker Compose v2. Для облака: Terraform >= 1.6.3, kubectl, Helm, YC CLI. В Windows используйте WSL2. Не запускайте Terraform без проверки стоимости облачных ресурсов.

```bash
cd credit-scoring-mlops
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
# Linux CPU, чтобы не загружать CUDA-зависимости PyTorch:
pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-training.txt
# На macOS: вместо двух команд выше pip install -r requirements.txt
python -m pytest -q -rs
dvc repro
```

DVC загружает оригинальный XLS UCI, сверяет SHA-256, выполняет стратифицированное разбиение примерно 60/15/15/10 (train/validation/test/current), обучает две MLP и запускает ONNX-экспорт и CPU benchmark. Если скачивание недоступно, можно взять официальный XLS вручную и выполнить:

```bash
python -m credit_scoring.data --source uci --input /path/to/default-credit-card.xls
python -m credit_scoring.train
python -m credit_scoring.export --output-registry models/serving --test data/processed/test.csv
python -m credit_scoring.benchmark --model models/serving/versions/v1
```

Проверка ONNX на CPU и качества оптимизации:

```bash
python -m credit_scoring.export --registry models/serving --validate-only --test data/processed/test.csv
```

Файлы `conversion.json` в обеих версиях содержат метрики FP32/INT8 на validation и test, ошибки вероятностей и размеры моделей. `metadata.json` хранит параметры обучения и test-метрики PyTorch. Исходная доля challenger в реестре равна 0%.

Локальный режим с ONNX API:

```bash
make serve
# Другой терминал
bash scripts/ci/smoke.sh
python -m scripts.load_test
```

Swagger: http://127.0.0.1:8000/docs. Метрики: http://127.0.0.1:8000/metrics.

### Docker Compose: frontend + backend + DVC trainer

```bash
python -m credit_scoring.lifecycle bootstrap --registry models/serving
python -m credit_scoring.lifecycle experiment --percent 50
export API_KEY=demo-key
docker compose up --build -d credit-api frontend
```

Frontend: http://127.0.0.1:8080 (в поле API key введите `demo-key`). Backend: http://127.0.0.1:8000/docs. `runtime/` содержит локальный аналог Object Storage; registry перечитывает manifest каждые 60 секунд. Команда bootstrap выполняется один раз и не перезаписывает существующий реестр. Для смены источника данных создайте новый URI, а не затирайте старые версии.

```bash
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
docker compose --profile jobs run --rm trainer python -m credit_scoring.drift

# Для проверки retrain сначала отключите активный эксперимент.
python -m credit_scoring.lifecycle experiment --percent 0
docker compose --profile jobs run --rm trainer python -m credit_scoring.lifecycle retrain --min-new-rows 100
```

Trainer содержит DVC и Git. Для работы с версиями внутри контейнера монтируется репозиторий, а credentials передаются извне:

```bash
docker compose --profile jobs run --rm -v "$PWD:/workspace" -w /workspace trainer dvc repro
# После настройки remote, с переменными AWS_ACCESS_KEY_ID и AWS_SECRET_ACCESS_KEY:
docker compose --profile jobs run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
  -v "$PWD:/workspace" -w /workspace trainer dvc pull
```

### Режим без сети / ONNX (только smoke)

При наличии уже установленных `torch`, `numpy`, `pandas`, `scikit-learn`, `fastapi`, `uvicorn`, `httpx`, `prometheus-client`, `pytest`:

```bash
make offline
make offline-serve
# Второй терминал:
bash scripts/ci/smoke.sh
python -m scripts.load_test --data work/offline/data/test.csv
```

Для проверки логики мониторинга без Evidently:

```bash
python -m credit_scoring.lifecycle --storage work/offline/runtime bootstrap \
  --data work/offline/data --registry work/offline/registry --allow-native
python -m credit_scoring.drift --storage work/offline/runtime --engine torch --skip-evidently
```

Синтетический режим используется для smoke-тестов, в том числе без сети. Результаты основного эксперимента на UCI приведены в [отчёте benchmark](docs/BENCHMARK.md).

## 4. Версии данных (DVC) и моделей

```bash
dvc remote add -d cloud s3://YOUR_ARTIFACT_BUCKET/dvc
dvc remote modify cloud endpointurl https://storage.yandexcloud.net
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...
dvc push
git add .dvc/config dvc.yaml dvc.lock params.yaml
git commit -m 'Version credit data and models'
# В новом клоне после установки зависимостей: dvc pull
```

`dvc.lock` получен фактическим запуском `dvc repro`. Данные и обученные веса в рабочей копии находятся в `data/processed/` и `models/{registry,serving}/` и восстанавливаются через DVC. В Git включаются код, lock-файл и агрегированные отчёты. DVC хранит исходные результаты воспроизводимого initial pipeline, отдельный S3 registry используется для онлайн-версий. CI публикует артефакты pipeline; для DVC remote необходимо задать переменные и secrets GitHub (см. ниже).

## 5. Облако

### 5.1 Terraform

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

### 5.2 Доставка, credentials и мониторинг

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

### 5.3 CI/CD

PR в `main` запускает тесты, Terraform validate, рендер Kustomize, DVC pipeline, сборку, smoke и сканирование. Успешная проверка `main` публикует образы в GHCR с тегом SHA коммита. Для облачного деплоя используется ручной запуск workflow с `deploy_cloud=true`. Production запускается после успешного staging. [Успешный прогон GitHub Actions](https://github.com/zigered4-ux/automatization-project/actions/runs/47372885550) · [Образы и дайджесты GHCR](reports/github_actions.json)

Настройки репозитория:

- `ENABLE_DEPLOY=true` и ручной параметр `deploy_cloud=true` требуются для облачного деплоя. Публикация DVC в настроенный удалённый backend также требует ручного запуска с `deploy_cloud=true`.
- Для каждого environment variables `STORAGE_URI`, `INGRESS_HOST`; secrets `KUBECONFIG_B64` (base64 kubeconfig с ограниченными правами), `API_KEY`.
- Self-hosted runner с label `credit-deploy`, доступом к API cluster из `admin_cidrs`, kubectl, curl, python3. Не запускайте непроверенный PR на этом runner. Если kubeconfig использует `yc` exec auth, runner должен иметь YC CLI и подходящую авторизацию; предпочтительны краткоживущие credentials.
- Опционально repo variable `DVC_REMOTE_URL`; secrets `DVC_ACCESS_KEY_ID`, `DVC_SECRET_ACCESS_KEY`.

Trivy блокирует секреты и исправимые HIGH/CRITICAL уязвимости runtime образов; IaC misconfig report сохраняется как artifact для ручной оценки. Перед production устраните результаты сканирования, обновив совместимые пакеты/образы. При ошибке rollout, smoke или проверки Prometheus скрипт возвращает предыдущие образы API, frontend и CronJob, если они уже были развёрнуты. Ошибка staging блокирует запуск production. CI не переключает model registry, это отдельный процесс, описанный ниже.

### 5.4 Airflow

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

## 6. Monitoring и A/B

Evidently сравнивает `data/reference.csv` и `data/current.csv`. Drift threshold: доля сдвинувшихся признаков >=30%. PSI для каждого признака и predicted probability. Метрики качества сравниваются с `data/validation.csv`, но вычисляются только при наличии ≥100 размеченных строк и ≥20 наблюдений каждого класса. Деградация: ROC-AUC drop >0.05 или Brier score increase >0.03. Concept drift — **сигнал**, изменение фактической доли дефолта в одном из пяти score bins >0.15 при ≥30 наблюдениях в обоих окнах, не доказательство изменения P(y|X). Без зрелых labels статус неизвестен, а не False.

Внешний ETL обновляет `data/current.csv` в storage. Учебный пример использует независимую выборку current; реальный источник должен исключать повторы, предоставлять обезличенные признаки и зрелые labels только после горизонта дефолта. Подробности контракта и запуска в `docs/ARCHITECTURE.md`.

```bash
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 10
# После оценки: 50% для A/B (в учебной среде, не решение о выдаче кредита)
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 50
python -m credit_scoring.ab_test --input /path/to/labeled_predictions.csv
# После ручной проверки метрик, состава выборки и fairness:
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" promote --version v2
# Быстрое выключение challenger:
python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 0
```

Распределение стабильное по псевдониму клиента, а не по случайному запросу. `labeled_predictions.csv`: `request_id,arm,version,probability,target` (join предсказаний с фактом извне). Источники, которые связывают outcome с request id, не входят в проект банка, поэтому требуется предоставить файл извне. Смена candidate не выполняется во время эксперимента. Promotion сохраняет предыдущую champion в роли challenger с 0% трафика, что позволяет откатить модель через повторный `promote --version ...`.

Переобучение запускается только при новых labels (хэш текущего окна изменился) и наличии data drift, performance decay, concept drift signal или ≥1000 новых строк. При запуске recent данные делятся на train/holdout; candidate сравнивается с champion на fixed validation и recent holdout. Допуски ROC-AUC ≤0.02 падения, Brier ≤0.02 роста; плюс ONNX gate. Обученный кандидат не продвигается автоматически: публикуется под уникальной версией, доля 0%, результаты сохраняются в S3. Этот подход отделяет deployment приложения от выбора модели.

Grafana:

```bash
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
# http://127.0.0.1:3000, admin и GRAFANA_ADMIN_PASSWORD
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093
```

Панели: RPS, p95, error rate, A/B, CPU/memory, replicas, доля drift, ROC-AUC, PSI, concept signal/labels и Loki logs. Без webhook алерты видны в Alertmanager, с webhook доставляются во внешний канал. См. `docs/RUNBOOK.md`.

## 7. Результаты итоговой проверки

Обе нейросети обучены по 20 эпох на оригинальных данных UCI. Использованы 30 000 наблюдений. Train, validation, test и current содержат 17 996, 4 500, 4 500 и 3 004 строк соответственно. Совпадающие наборы признаков сгруппированы до разбиения. Повторный прогон DVC воспроизвёл 24 файла с теми же SHA-256.

| Модель на независимом test | ROC-AUC | PR-AUC | F1 | Accuracy | Brier |
|---|---:|---:|---:|---:|---:|
| v1 PyTorch FP32 | 0.7715 | 0.5578 | 0.5040 | 0.8202 | 0.1351 |
| v1 ONNX FP32 | 0.7715 | 0.5578 | 0.5040 | 0.8202 | 0.1351 |
| v1 ONNX INT8 | 0.7723 | 0.5582 | 0.5025 | 0.8218 | 0.1349 |
| v2 PyTorch FP32 | 0.7711 | 0.5575 | 0.4850 | 0.8211 | 0.1343 |
| v2 ONNX FP32 | 0.7711 | 0.5575 | 0.4850 | 0.8211 | 0.1343 |
| v2 ONNX INT8 | 0.7709 | 0.5570 | 0.4832 | 0.8218 | 0.1343 |

INT8 уменьшил размер ONNX на 39.0% для v1 и на 54.8% для v2. На test максимальное отклонение вероятности v2 достигло 0.07748. Полные метрики, включая Precision и Recall, сохранены в [отчёте эксперимента](reports/uci_evaluation.json).

На Apple M1 Pro выполнено 18 CPU-замеров и 3 замера PyTorch на GPU через Metal. На RunPod получены 18 CPU-замеров и 6 CUDA-замеров PyTorch и ONNX на NVIDIA A40. При batch 1 p95 ONNX FP32 составил 0.1131 мс на A40 и 0.0132 мс на CPU того же стенда. Для интерактивного production API стартовый вариант — ONNX FP32 на CPU с одним потоком и тремя репликами. Действующие requests — 250m CPU и 128 MiB RAM, limits — 1 CPU и 512 MiB. Масштабирование использует целевую загрузку CPU 70%. [Таблица замеров и обоснование](docs/BENCHMARK.md)

Локально прошли 12 тестов, Compose отправил 600 из 600 запросов без ошибок при concurrency 1/8/32. A/B распределил 1 000 ключей между v1 и v2 в пропорции 497/503. Terraform прошёл локальную валидацию семи конфигураций. В Kind проверены оба Kustomize overlay. [Результаты и ограничения стенда](docs/VALIDATION.md) · [Runbook](docs/RUNBOOK.md)

## 8. Доказательства локального прогона

![Прогноз на frontend](docs/screenshots/frontend.png)
![Ответ API в Swagger](docs/screenshots/swagger-prediction.png)

- [Запущенные контейнеры Docker Compose](docs/screenshots/docker-compose.png)
- [Terraform validation](docs/screenshots/terraform-validate.png)
- [Evidently drift report](docs/screenshots/evidently-drift.png)
- [Prometheus targets](docs/screenshots/prometheus-targets.png)
- [Grafana dashboard](docs/screenshots/grafana-dashboard.png)
- [Записи предсказаний в Loki](docs/screenshots/loki-logs.png)
- [Kubernetes pods](docs/screenshots/kubernetes-pods.png)
- [Регистрация Airflow DAG в CLI](docs/screenshots/airflow-dag.png)
- [Выполнение Airflow DAG и quality gate](docs/screenshots/airflow-dag-run.png)
- [Успешный прогон GitHub Actions](docs/screenshots/github-actions.png)

Для `terraform plan` нужен доступ к Yandex Cloud через CLI. Облачное развёртывание требует привязанного платёжного аккаунта. Статусы GitHub Actions, GHCR и сканирования образов собраны в итоговом отчёте. [Итоговая проверка](docs/VALIDATION.md)

## Источники

- Yeh, I. (2009). Default of Credit Card Clients [Dataset]. UCI Machine Learning Repository. DOI: https://doi.org/10.24432/C55S3H, CC BY 4.0. Преобразования: выбор 23 признаков, исключение ID, переименование target и стратифицированное разбиение.
- https://yandex.cloud/en/docs/terraform/tutorials/terraform-state-storage
- https://yandex.cloud/en/docs/managed-kubernetes/operations/connect/security-groups
- https://yandex.cloud/en/docs/terraform/resources/kubernetes_cluster
- https://yandex.cloud/en/docs/terraform/resources/kubernetes_node_group
- https://docs-old.evidentlyai.com/presets/data-drift
- https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html
- https://airflow.apache.org/docs/helm-chart/stable/index.html
