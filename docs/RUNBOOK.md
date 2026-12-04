# Runbook: реагирование на инциденты

## API

**Сигналы:** CreditApiUnavailable, CreditApiErrorRate (>5% 5xx), CreditApiErrorsInLogs, CreditPodRestart.

1. В Alertmanager/Grafana подтвердить длительность и проверить долю ошибок/период последнего релиза. `kubectl -n credit get pods -o wide`, `kubectl -n credit describe deploy credit-api`.
2. `kubectl -n credit logs -l app=credit-api --tail=100 --all-containers=true` или Loki `{namespace="credit",container="api"}`. Не выгружать реальные запросы/секреты. Проверить readiness, OOM, image pull, доступ S3 и schema.
3. При проблеме новой версии `kubectl -n credit rollout undo deployment/credit-api`, затем `kubectl -n credit rollout status deployment/credit-api --timeout=300s`. При ошибке frontend — отдельно `rollout undo deployment/credit-frontend`. CI сам откатывает образы при проблеме smoke/rollout.
4. Запустить `scripts/ci/smoke.sh` через port-forward и `scripts/ci/monitor.sh`, убедиться что RPS восстановлен, 5xx ниже порога. Зафиксировать время, версию, причину, влияние и корректирующее действие.

## Latency

**Сигнал:** CreditApiLatency: p95 >250 ms 5 минут.

Проверить RPS, CPU throttling, requests/limits, количество ready replicas и HPA (`kubectl -n credit get hpa`, `kubectl top pods -n credit`), storage failures. Убедиться, что ONNX engine активен, `MODEL_THREADS=1` и число workers равно 1. При устойчивой перегрузке увеличить min/max replicas после проверки node capacity, провести benchmark. Не увеличивать GPU автоматически для маленькой MLP. Проверить уменьшение p95 и отсутствие роста 5xx.

## Registry

**Сигнал:** CreditRegistryRefreshFailure. Прежняя модель продолжает обслуживать запросы, если ошибка возникла после успешного startup.

Проверить `registry/manifest.json`, доступ S3 credentials и наличие обоих `versions/<version>` artifacts/metadata. Не перезаписывать опубликованные файлы. Если проблема challenger, `python -m credit_scoring.lifecycle --storage "$STORAGE_URI" experiment --percent 0`; при повреждении его артефактов восстановить предыдущую версию manifest из versioned S3 после остановки DAG. Если champion деградировал, согласовать возврат предыдущей версии и `promote --version <previous>`. Подождать до 60 секунд для refresh и проверить версию API. При cold start без storage сервис не готов: восстановить доступ, не подменять неизвестной моделью.

## Drift

**Сигналы:** CreditDataDrift, CreditPerformanceDecay, CreditConceptDriftSignal, CreditLabelsUnavailable, CreditDriftReportStale.

1. Проверить время загрузки current snapshot, хэш, схему, sample size, наличие labels и зрелость дефолтов. `kubectl -n credit get cronjob,job`, `kubectl -n credit logs job/<job>`; Airflow task log.
2. Открыть `reports/data_drift.html` и `reports/drift_summary.json` в storage. Сопоставить с изменением продукта/популяции. Data drift не означает ухудшение. Отсутствие labels не означает отсутствие деградации.
3. При ошибке job исправить источник/credentials и создать разовый запуск: `kubectl -n credit create job --from=cronjob/credit-drift credit-drift-manual-$(date +%s)`.
4. При подтвержденной деградации и зрелых labels запустить Airflow DAG. Посмотреть отчет `reports/retraining/<version>.json`. Если rejected, разбирать качество, не переключать автоматически.
5. Если accepted, провести A/B на согласованной выборке, проверку калибровки/fairness и бизнес-метрик. Продвижение — после ручного решения. При ухудшении отключить challenger (`experiment --percent 0`).

## Проверка мониторинга

Проверить `kubectl -n monitoring get pods,servicemonitor,prometheusrule`. Prometheus query `up{namespace="credit",service="credit-api"}`. Loki запрос `{namespace="credit"}`. Проверить наличие `push_time_seconds{job="credit-drift"}` после job. Если webhook настроен, проверить тестовый алерт в согласованном канале; без webhook алерты доступны в Alertmanager UI. После устранения инцидента убедиться, что alert resolved.

## Повтор локальной проверки

Из корня репозитория, с активным Python-окружением и Docker Desktop:

```bash
dvc repro
python -m credit_scoring.export --registry models/serving --validate-only --test data/processed/test.csv
python -m pytest -q
export API_KEY=demo-key
docker compose up --build -d credit-api frontend
bash scripts/ci/smoke.sh http://127.0.0.1:8000
python -m scripts.load_test --url http://127.0.0.1:8000/api/predict
```

Перед первым запуском Compose инициализируйте файловый реестр командой `python -m credit_scoring.lifecycle bootstrap --registry models/serving`. Для A/B назначьте долю challenger командой `python -m credit_scoring.lifecycle experiment --percent 50`. Перед переобучением отключите эксперимент. Для проверки отказа используйте отдельный URI реестра, чтобы не менять действующие версии приложения.

Для отдельной проверки DVC внутри trainer без bind mounts соберите образ и запустите его с Git-репозиторием в `/app`:

```bash
docker build -f deployment/docker/trainer.Dockerfile -t credit-trainer:local .
docker run --rm credit-trainer:local sh -ec 'git init -q && dvc repro && dvc status'
```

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
