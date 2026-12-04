# Архитектура и контракты

## Потоки данных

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

1. `data.py` загружает UCI и валидирует 23 числовых признака, исключает ID. `target`: 0 — без дефолта, 1 — дефолт. Нет imputation в модели: входы должны быть конечными. Train, validation, test и current делятся со стратификацией по target. Строки с совпадающими 23 признаками входят в одну группу разбиения. На UCI все шесть попарных пересечений групп равны нулю. `reference.csv` — подвыборка train для data drift. Нормализация (mean/std) вычисляется только на train и включена в граф модели, чтобы ONNX и PyTorch получали одинаковые сырые данные.
2. MLP: 23→64→32→1 (v1), 23→96→48→1 (v2), ReLU, dropout 0.1, BCEWithLogitsLoss, AdamW. Сохраняется лучшая по validation ROC-AUC эпоха. Sigmoid преобразует логит в вероятность. Benchmark на независимом test. ONNX FP32 и INT8 оцениваются на validation и test. Приёмка конвертации использует validation, независимый test используется для отчётных метрик. `serving_file` выбирает INT8, если он компактнее FP32 и прошел проверку; иначе FP32.
3. FastAPI загружает артефакты версий из S3 или локального каталога, в зависимости от URI реестра. Реестр обновляется атомарно внутри процесса (manifest+модели). При ошибке загрузки сохраняется предыдущая конфигурация и логируется событие. Один worker на pod; HPA масштабирует pods, Prometheus агрегирует metrics. В production S3 bucket должен быть доступен, а версии не должны перезаписываться. Docker образ содержит initial ONNX artifacts для локального запуска; cloud registry является источником истины.
4. Данные и артефакты pipeline версионируются DVC, metadata и `manifest.json` онлайн-реестра — отдельно в versioned Object Storage. Секреты хранятся в Kubernetes Secret с KMS encryption at rest, не в git. TLS ingress. Private nodes ходят в интернет через NAT. Calico ограничивает доступ к API/Frontend; egress оставлен для storage/DNS. Для промышленной сети ограничить egress private endpoints/proxy, настроить workload identity и ротацию ключей. State хранится в отдельном приватном bucket, с versioning; применять Terraform одним оператором/CI job одновременно.

## API

`GET /health/live`, `GET /health/ready`, `GET /api/schema`, `GET /metrics`, `POST /api/predict`.

POST JSON имеет поля `customer_key` (неперсональный стабильный идентификатор для эксперимента) и `features` (словарь ровно из 23 имен). `X-API-Key` при включенном ключе. Ответ:

```json
{"request_id":"b3a0...","probability":0.23,"prediction":0,"version":"v1","arm":"champion"}
```

Число в примере условное. `prediction` по порогу 0.5 — учебная классификация, не банковское решение. 401 при неверном ключе, 422 при неверной схеме, 503 при ошибке инференса. В логах нет сырых признаков и customer_key, но prediction event включает request_id и score; эти данные все равно требуют ограниченного доступа и retention. Банк должен реализовать авторизованный join исходов.

## Object Storage

```text
s3://bucket/credit/
  data/
    metadata.json
    train.csv
    validation.csv
    test.csv
    reference.csv
    current.csv
  registry/
    manifest.json
    versions/v1/{model.pt,model.onnx,model.int8.onnx,metadata.json,conversion.json,history.json}
    versions/v2/...
    versions/v-<hash>/...
  reports/
    data_drift.html
    drift_summary.json
    retraining/v-<hash>.json
```

`data/current.csv`: те же признаки, опционально `target`. Обновлять оконный snapshot атомарной загрузкой объекта. Если labels отсутствуют, нет расчета quality/concept signal и нет запуска обучения. Для real data требуется отдельный ETL/обезличивание, политика зрелости labels и отбор непересекающихся окон; не повторно загружать те же записи как новые. `metadata.json` исходного train фиксирует происхождение и seed. Исторический train immutable; при масштабировании нужен versioned накопительный labeled dataset и временное разделение данных. В текущем учебном pipeline каждый retrain добавляет только последний current snapshot к исходному train.

`manifest.json`: `{ "champion": "v1", "challenger": "v2", "challenger_percent": 0 }`. При оценке сохраняется `last_evaluated_sha256`. Кандидат публикуется после quality gate, потом изменяется pointer manifest. Для предотвращения перезаписи во время эксперимента retrain пропускает активный A/B. Airflow ограничивает один active run. Manual promotion выполняется при остановленном DAG, так как полноценный distributed compare-and-swap для manifest не реализован.

Переобучение требует нового snapshot с фактическими исходами. Его запускает сигнал дрифта данных, деградации качества или concept drift либо накопление 1 000 размеченных строк. На фиксированной validation и recent holdout допустимы снижение ROC-AUC и рост Brier score до 0,02. Кандидат также проходит проверку ONNX и после публикации получает 0% трафика до ручного запуска A/B.

## Observability

| Слой | Метрики / логи |
|---|---|
| API | HTTP status, p95, throughput, prediction score histogram и версионные счетчики |
| K8s | kube-state-metrics, kubelet/cAdvisor, node exporter; CPU, RAM, restarts, replicas |
| Drift job | Evidently, PSI, current AUC/Brier и их изменения, proxy concept drift, label availability, timestamp Pushgateway |
| Logs | Alloy читает stdout pods namespace credit, Loki хранит 7 дней, Grafana logs panel, Loki ruler alerts |

Дрифт данных фиксируется, когда Evidently отмечает изменение как минимум 30% признаков. При расчёте через PSI порог по отдельному признаку составляет 0,2. Деградация качества фиксируется при снижении ROC-AUC более чем на 0,05 или росте Brier score более чем на 0,03 относительно validation. Для расчёта в каждом окне нужно не менее 100 размеченных записей и 20 записей каждого класса. Сигнал concept drift проверяет пять диапазонов прогнозного риска и срабатывает при изменении доли дефолтов более чем на 15 процентных пунктов в диапазоне с минимум 30 наблюдениями в каждом окне.

Мониторинг качества требует labels после горизонта дефолта. Не приравнивать изменение входных распределений к concept drift. Выбранный сигнал по score bins является приближением; дополнительно нужны cohort analysis и проверка conditional relationship. A/B следует оценивать на зрелых labels, не смешивать версии, учитывать confidence intervals, повторных клиентов, class imbalance, fairness и selection bias.

## Риски и допущения

Учебная система не является сертифицированной кредитной моделью. UCI — исторические данные Тайваня 2005 года; их нельзя автоматически переносить на новый рынок. Демографические признаки используются для воспроизведения схемы UCI, но требуют правовой оценки, исключения/ограничения и проверки групповой справедливости перед реальным использованием. Порог 0.5 задан для демонстрации. Не предоставлены бизнес-ограничения, PD calibration и SLA, поэтому пороги алертов и resource limits — стартовые допущения. Не включены HA хранилище мониторинга, enterprise IAM, disaster recovery и IaC distributed state locking. Не выполняйте apply на реальный банковский контур без проверки.

## Локальный стенд

Docker Compose проверяет путь Nginx → FastAPI → ONNX с реестром в файловом каталоге. Kind запускает те же Kubernetes workloads. Для локальной проверки объектного реестра применяется SeaweedFS. В облачной конфигурации endpoint задаётся для Yandex Object Storage. См. [результаты проверки](VALIDATION.md).
