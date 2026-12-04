# Итоговая проверка проекта

Дата прогона — 3 декабря 2026 года. Стенд — MacBook Pro Apple M1 Pro, macOS 14.5, Docker Desktop 28.3.2, локальный Kind с Kubernetes 1.32.2. Для обучения, экспорта, замеров и проверок использовались реальные артефакты UCI. Синтетические данные использовались в автоматических тестах.

| Проверка | Статус | Результат | Ограничения |
|---|---|---|---|
| Обучение UCI | PASSED | Две MLP по 20 эпох, все 30 000 строк. Повторный `dvc repro --force prepare train export` дал те же SHA-256 для 24 файлов. | Битовая идентичность подтверждена в том же окружении. |
| ONNX | PASSED | Обе версии прошли ONNX checker и проверку FP32 с PyTorch. Max Δ вероятности ≤2.38e-07. | ONNX Runtime CPU. |
| Quantization | PASSED | Обе версии прошли validation gate. INT8 уменьшил размер v1 на 39.0%, v2 на 54.8%. | Max Δ вероятности v2 на независимом test составил 0.07748. |
| CPU benchmark | PASSED | 18 комбинаций PyTorch FP32, ONNX FP32, ONNX INT8, batch 1/32/256, threads 1/2. | Один физический CPU. |
| GPU benchmark, PyTorch MPS | PASSED | 3 замера на Apple GPU, синхронизация Metal и возврат результата на CPU входят в latency. | Показатели относятся к MPS и этому компьютеру. |
| GPU benchmark, CUDA и ONNX | BLOCKED | CUDA недоступна. CoreML на этом хосте допускает исполнение части графа на CPU. | Нужен CUDA-стенд с NVIDIA GPU. |
| Docker Compose | PASSED | Собраны backend, frontend, trainer и Airflow. Проверены frontend, Swagger, API и ответы 200/401/422. A/B 497/503 по 1 000 ключам. HTTP нагрузка 600/600. | Docker Desktop, один процесс API. |
| Kubernetes | PASSED | Оба overlay прошли строгую серверную проверку. Frontend откатился на предыдущую ревизию до 2/2 готовых реплик. Проверены TLS Ingress и CPU-метрики HPA. | Проверка изоляции трафика требует CNI с поддержкой NetworkPolicy. |
| Monitoring | PASSED | Два активных targets API, Grafana, записи Loki, тестовый алерт в Alertmanager и отчёт Evidently. | Алерт проверен локально. |
| Переобучение и gate | PASSED | Кандидат после 20 эпох опубликован с долей 0%, повторный запуск пропустил тот же snapshot. Слабый кандидат отклонён. | Оба сценария прошли через CLI lifecycle на UCI. |
| Airflow | PASSED | DAG импортирован без ошибок в Airflow 3.4.0. В Airflow 3.1.8 `dags test` в Kind создал pod через KubernetesPodOperator, принял кандидата и опубликовал его в локальном S3. | Выполнение по расписанию с новым Helm-релизом не подтверждено. |
| CI/CD на GitHub | BLOCKED | `actionlint` и локальные проверки прошли. У проекта нет remote и целевого GitHub-репозитория. | Ожидается назначение репозитория для hosted run и GHCR. |
| Trivy исходников и IaC | PASSED | Скан не обнаружил секретов и находок IaC HIGH/CRITICAL после исправлений. | Результаты сканирования образов приведены отдельно. |
| Trivy образов | FAILED | Backend, frontend и trainer прошли порог с 0 исправимых HIGH/CRITICAL. Финальный Airflow дал 85 срабатываний по 84 идентификаторам. | У части записей Trivy показал версии ниже фактически установленных в DHI-образе. Блокирующий порог сохранён. |
| DVC в trainer | PASSED | Полный pipeline из оригинального UCI и повтор train/export/benchmark на итоговых зависимостях в Linux-контейнере. | Модели PyTorch, ONNX FP32 и INT8 дополнительно проверены в контейнере. |
| Автоматические тесты | PASSED | 12 тестов. Дополнительно `compileall`, `node --check`, `bash -n`, `actionlint`. | `pytest` сообщает предупреждения о совместимости TestClient с httpx и устаревшем TorchScript-экспорте. |
| Terraform | PASSED | `fmt -check -recursive`, `init -backend=false` и `validate` для 3 root-конфигураций и 4 модулей. Provider Yandex Cloud v0.259.0. | Проверка использует локальную схему provider. |
| Yandex Cloud plan | BLOCKED | Для `terraform plan` нужны credentials и значения реальной среды. | Недоступны в текущем окружении. |
| Terraform apply и cloud deploy | SKIPPED | Облачное развертывание требует согласованного окружения и разрешения. | `ENABLE_DEPLOY=true` требуется только для включения job развёртывания. |
| Документация | PASSED | README, ARCHITECTURE, BENCHMARK, RUNBOOK, VALIDATION и фактические скриншоты. | Доступные доказательства перечислены в README. |

## Данные и артефакты

- Оригинальный архив расположен в `data/raw/default-credit-card-clients.zip` в рабочей копии. SHA-256 XLS записан в отчёте. Попарные пересечения признаков между train, validation, test и current равны нулю. Нормализация каждой модели совпала с расчётом по train. [Аудит данных и метрики](../reports/uci_evaluation.json)
- Параметры разбиения и эпохи фиксируются в DVC, параметры обучения и история записаны в `models/serving/versions/v1/` и `v2/`. Весовые файлы, ONNX и CSV восстанавливаются из DVC-кэша или повторным запуском pipeline. [DVC lock](../dvc.lock) · [Сравнение SHA-256](../reports/dvc_reproducibility.txt)
- Сырые замеры доступны в [benchmark.json](../reports/benchmark.json), [benchmark.csv](../reports/benchmark.csv) и [http_load.json](../reports/http_load.json). Метрики PyTorch и ONNX на независимом test и production-конфигурация приведены в [отчёте benchmark](BENCHMARK.md).
- Фактические проверки HTTP и инфраструктуры собраны в [результатах Compose](../reports/compose_validation.json), [Terraform](../reports/terraform_validation.txt) и [тестах](../reports/tests.txt).

## Исправленные ошибки

- DVC 3.59.2 падал с новым pathspec при попытке импорта `_DIR_MARK`. Зафиксирован совместимый pathspec 0.12.1.
- Исходное разбиение могло разнести совпадающие признаки между выборками. Стратификация теперь использует представителей групп, после неё все строки группы попадают в одну выборку. Разбиение recent train и holdout использует те же группы.
- В отчётах отсутствовали Accuracy и отдельные test-метрики ONNX. Экспорт сохраняет полный набор метрик и численные различия. `--validate-only` читает артефакты без их перезаписи.
- API возвращал 500 при NaN в JSON и при не-ASCII ключе. После исправления получены 422 и 401. Unit-тесты и CI smoke покрывают некорректные запросы.
- Benchmark мог учесть ONNX CUDA-сессию со смешанным размещением операций. Включён запрет CPU fallback, добавлены синхронизация MPS, размер файлов, версии и RSS.
- Правило Watchdog в Helm ссылалось на неопределённый receiver `null`. Добавлен receiver в основной и webhook-конфигурации Alertmanager.
- Обновлены FastAPI/Starlette, базовый образ Nginx, PyTorch, ONNX и Airflow после первого сканирования Trivy. Для ONNX 1.21.0 зафиксирован `ml-dtypes` 0.5.4, совместимый с установленным NumPy.
- Добавлен `USER` для Compose trainer. DVC мог завершаться ошибкой `getpwuid` при запуске с UID хоста, которого нет в `/etc/passwd` контейнера. В Grafana для долей задан диапазон 0–100%.
- Исправлены формат Terraform и deprecated CIDR-аргумент кластера. Обновлены Kubernetes security contexts и non-root пользователи контейнеров.
- GitHub workflow теперь отдельно проверяет ONNX, выполняет строгую проверку манифестов через Kind, собирает Airflow и проверяет импорт DAG. Проверка Prometheus выполняется под тем же rollback trap, что rollout и smoke.

## Изменённые файлы

- ML и API — `credit_scoring/{data,train,export,benchmark,api,lifecycle}.py`, `dvc.yaml`, `dvc.lock`, `requirements.txt`, `requirements-{serving,training}.txt`, `tests/test_core.py`.
- Оркестрация и доставка — `.github/workflows/ci-cd.yml`, `.github/actionlint.yaml`, `scripts/ci/{deploy,smoke}.sh`, Dockerfile для backend, frontend, Airflow и GPU, `compose.yaml`.
- Инфраструктура — `infrastructure/modules/kubernetes/main.tf`, lock-файлы root Terraform, `deployment/kubernetes/{base/frontend,base/jobs,benchmark-gpu,airflow-values}.yaml`, `deployment/monitoring/{metrics,prometheus-values,webhook-values}.yaml`, `deployment/monitoring/dashboard.json`.
- Артефакты — `reports/`, `docs/screenshots/`, README и четыре документа в `docs/`. Правила исключения локальных данных и ключей настроены в `.gitignore` и `.dockerignore`.

## Проверки локального стенда

- Оба overlay и CRD мониторинга прошли серверную валидацию. API ответил через Traefik по TLS с локальным сертификатом. Metrics Server передал CPU-метрики HPA. У frontend выполнены rollout и откат на предыдущую ревизию. При отдельной проверке API намеренно задан неверный путь probe. За короткий таймаут Kubernetes не зарегистрировал ревизию для `rollout undo`, после восстановления пути API вернулся в состояние 2/2. [Манифесты](../reports/kubernetes_validation.txt) · [Откат frontend](../reports/kubernetes_frontend_rollback.txt) · [Проба API](../reports/kubernetes_rollback.txt)
- Prometheus обработал метрики двух pod API. Alertmanager получил правило `CreditQaTest`. Loki вернул записи фактических предсказаний через Ingress. Evidently сравнил reference и current. ROC-AUC current равен 0.76984, PSI вероятности — 0.00730. [Проверка мониторинга](../reports/monitoring_validation.json) · [Отчёт Evidently](../reports/evidently_summary.json)
- В штатном сценарии lifecycle сохранил кандидата в отдельной версии и оставил v1 champion. В отрицательном сценарии кандидат обучался одну эпоху на сокращённой исторической выборке UCI с добавлением recent train. Кандидат не прошёл проверки на fixed validation и recent holdout. [Штатный запуск](../reports/retraining_uci.json) · [Отказ quality gate](../reports/retraining_gate.json)
- Для DAG выполнен ручной `airflow dags test` в Kind. Проверен результат в S3 и сохранены строки запуска pod и результата quality gate. Для образа 3.4.0 проверены `airflow db migrate`, список DAG без ошибок импорта и рендер Helm chart 1.22.0. [Выполнение DAG](../reports/airflow_run.txt) · [Манифест кандидата](../reports/airflow_retraining.json)
- В Airflow проверены фактические версии `linux-libc-dev`, `libzstd1`, `libpcre2`, `urllib3`, `msgpack` и `dnspython`. В их числе `linux-libc-dev` 6.12.118 и `urllib3` 2.8.0, хотя в отчёте сканера фигурировали 6.12.115 и 2.7.0. До сверки инвентаризации срабатывания остаются блокером поставки. [Trivy](../reports/trivy_validation.json)

- Для trainer проверены запуск DVC с UID хоста, полный цикл на UCI и финальная проверка экспортированных ONNX-артефактов внутри Linux arm64. [DVC в trainer](../reports/trainer_dvc.txt)
