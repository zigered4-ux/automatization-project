# Итоговая проверка проекта

Основной прогон выполнен 3 декабря 2026 года. Повторная проверка Airflow, CI и замеры CUDA выполнены 4 декабря. Локальный стенд — MacBook Pro Apple M1 Pro, macOS 14.5, Docker Desktop 28.3.2, локальный Kind с Kubernetes 1.32.2. Для CUDA использован Pod RunPod с NVIDIA A40. Для обучения, экспорта, замеров и проверок использовались реальные артефакты UCI. Синтетические данные использовались в автоматических тестах.

| Проверка | Статус | Результат | Ограничения |
|---|---|---|---|
| Обучение UCI | PASSED | Две MLP по 20 эпох, все 30 000 строк. Повторный `dvc repro --force prepare train export` дал те же SHA-256 для 24 файлов. | Битовая идентичность подтверждена в том же окружении. |
| ONNX | PASSED | Обе версии прошли ONNX checker и проверку FP32 с PyTorch. Max Δ вероятности ≤2.38e-07. | ONNX Runtime CPU. |
| Quantization | PASSED | Обе версии прошли validation gate. INT8 уменьшил размер v1 на 39.0%, v2 на 54.8%. | Max Δ вероятности v2 на независимом test составил 0.07748. |
| CPU benchmark | PASSED | По 18 комбинаций PyTorch FP32, ONNX FP32 и ONNX INT8 на Apple M1 Pro и Intel Xeon Gold 6342 в RunPod, batch 1/32/256, threads 1/2. | Два стенда. |
| GPU benchmark, PyTorch MPS | PASSED | 3 замера на Apple GPU, синхронизация Metal и возврат результата на CPU входят в latency. | Показатели относятся к MPS и этому компьютеру. |
| GPU benchmark, CUDA и ONNX | PASSED | Шесть замеров PyTorch FP32 и ONNX FP32 на NVIDIA A40, batch 1/32/256. У ONNX проверено исполнение через CUDA с отключённым CPU fallback. [JSON](../reports/benchmark_runpod.json) · [CSV](../reports/benchmark_runpod.csv) | Один тип NVIDIA GPU, время включает передачу данных. |
| Docker Compose | PASSED | Собраны backend, frontend, trainer и Airflow. Проверены frontend, Swagger, API и ответы 200/401/422. A/B 497/503 по 1 000 ключам. HTTP нагрузка 600/600. | Docker Desktop, один процесс API. |
| Kubernetes | PASSED | Оба overlay прошли строгую серверную проверку. Frontend откатился на предыдущую ревизию до 2/2 готовых реплик. Проверены TLS Ingress и CPU-метрики HPA. | Проверка изоляции трафика требует CNI с поддержкой NetworkPolicy. |
| Monitoring | PASSED | Два активных targets API, Grafana, записи Loki, тестовый алерт в Alertmanager и отчёт Evidently. | Алерт проверен локально. |
| Переобучение и gate | PASSED | Кандидат после 20 эпох опубликован с долей 0%, повторный запуск пропустил тот же snapshot. Слабый кандидат отклонён. | Оба сценария прошли через CLI lifecycle на UCI. |
| Airflow | PASSED | Airflow 3.4.0 и Helm chart 1.22.0 в Kind. DAG по расписанию завершился после штатного повтора. Контрольный запуск обновлённого образа прошёл с первой попытки. Ручной прогон на 3.1.8 опубликовал кандидата в локальном S3. | В двух прогонах на 3.4.0 задача пропустила повторное обучение по уже обработанным данным. |
| CI/CD на GitHub | PASSED | Тесты, DVC на UCI, ONNX, Terraform, Kind, сборка, smoke и Trivy завершились успешно. Для четырёх образов сверены дайджесты напрямую в GHCR без авторизации. [Прогон](https://github.com/zigered4-ux/automatization-project/actions/runs/47372885550) · [GHCR](../reports/github_actions.json) | Staging и production пропущены. |
| Trivy исходников и IaC | PASSED | 0 секретов и 0 находок IaC HIGH/CRITICAL локально и в GitHub. | В GitHub отчёт IaC доступен в артефактах прогона. |
| Trivy образов | PASSED | Backend, frontend, trainer и Airflow прошли Trivy 0.77.0 с 0 исправимых HIGH/CRITICAL. | Linux ARM64 локально, Linux AMD64 в GitHub Actions. |
| DVC в trainer | PASSED | Полный pipeline из оригинального UCI и повтор train/export/benchmark на итоговых зависимостях в Linux-контейнере. | Модели PyTorch, ONNX FP32 и INT8 дополнительно проверены в контейнере. |
| Автоматические тесты | PASSED | 12 тестов. Дополнительно `compileall`, `node --check`, `bash -n`, `actionlint`. | `pytest` сообщает предупреждения о совместимости TestClient с httpx и устаревшем TorchScript-экспорте. |
| Terraform | PASSED | `fmt -check -recursive`, `init -backend=false` и `validate` для 3 root-конфигураций и 4 модулей. Provider Yandex Cloud v0.259.0. | Проверка использует локальную схему provider. |
| Yandex Cloud plan | BLOCKED | Для проверки подготовлены конфигурации bootstrap, staging и production. | Яндекс запросил подтверждение входа в CLI. |
| Terraform apply и cloud deploy | SKIPPED | Staging, мониторинг развёртывания и production в Yandex Cloud пропущены. | Облаку нужен привязанный платёжный аккаунт. GitHub workflow требует `ENABLE_DEPLOY=true` и ручной параметр `deploy_cloud=true`. |
| Документация | PASSED | README, схема и контракты системы, руководство по запуску и развёртыванию, бенчмарки и отчёт проверки. | [Скриншоты проверок](#скриншоты) |

## Данные и артефакты

- Оригинальный архив расположен в `data/raw/default-credit-card-clients.zip` в рабочей копии. SHA-256 XLS записан в отчёте. Попарные пересечения признаков между train, validation, test и current равны нулю. Нормализация каждой модели совпала с расчётом по train. [Аудит данных и метрики](../reports/uci_evaluation.json)
- Параметры разбиения и эпохи фиксируются в DVC, параметры обучения и история записаны в `models/serving/versions/v1/` и `v2/`. Весовые файлы, ONNX и CSV восстанавливаются из DVC-кэша или повторным запуском pipeline. [DVC lock](../dvc.lock) · [Сравнение SHA-256](../reports/dvc_reproducibility.txt)
- Сырые замеры доступны в [результатах Apple M1 Pro](../reports/benchmark.json), [результатах RunPod](../reports/benchmark_runpod.json) и [http_load.json](../reports/http_load.json). Метрики PyTorch и ONNX на независимом test и production-конфигурация приведены в [отчёте benchmark](BENCHMARK.md).
- Фактические проверки HTTP и инфраструктуры собраны в [результатах Compose](../reports/compose_validation.json), [Terraform](../reports/terraform_validation.txt) и [тестах](../reports/tests.txt).

## Скриншоты

| Проверка | Скриншоты |
|---|---|
| Сервис | [Веб-интерфейс](screenshots/frontend.png), [запрос в Swagger](screenshots/swagger-prediction.png), [Docker Compose](screenshots/docker-compose.png) |
| Инфраструктура | [Terraform validate](screenshots/terraform-validate.png), [Pod в Kind](screenshots/kubernetes-pods.png) |
| Мониторинг | [Evidently](screenshots/evidently-drift.png), [Prometheus](screenshots/prometheus-targets.png), [Grafana](screenshots/grafana-dashboard.png), [Loki](screenshots/loki-logs.png) |
| Автоматизация | [Airflow DAG](screenshots/airflow-dag.png), [выполнение DAG](screenshots/airflow-dag-run.png), [GitHub Actions](screenshots/github-actions.png) |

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
- Уровень логирования Airflow скорректирован для двух команд CI, читающих JSON. Установка Helm ожидает миграцию базы до проверки готовности scheduler и DAG processor.
- Образ Airflow включает StatsD для метрик Helm. Таймаут запроса worker к Execution API увеличен до 60 с после того, как первый запрос на локальном стенде занял около 40 с. [Параметр Airflow](https://airflow.apache.org/docs/apache-airflow/stable/configurations-ref.html#execution-api-timeout)
- Backend, trainer и Airflow получили обновление OpenSSL 3.5.10 из Debian Security. [Бюллетень DSA-6682-1](https://security-tracker.debian.org/tracker/DSA-6682-1)
- Для GPU-образа зафиксирован ONNX Runtime GPU 1.20.2, доступный для Linux AMD64. С этой версией выполнены все шесть CUDA-замеров. [Пакет PyPI](https://pypi.org/project/onnxruntime-gpu/1.20.2/)
- Для FastAPI 0.165.0 зафиксирован OpenTelemetry API 1.45.3. После появления версии 1.46.0 в GitHub Actions изменившаяся сигнатура `get_logger` вызывала ошибки в запросах к API.

## Изменённые файлы

- ML и API — `credit_scoring/{data,train,export,benchmark,api,lifecycle}.py`, `dvc.yaml`, `dvc.lock`, `requirements.txt`, `requirements-{serving,training}.txt`, `tests/test_core.py`.
- Оркестрация и доставка — `.github/workflows/ci-cd.yml`, `.github/actionlint.yaml`, `scripts/ci/{deploy,smoke}.sh`, Dockerfile для backend, frontend, Airflow и GPU, `compose.yaml`.
- Инфраструктура — `infrastructure/modules/kubernetes/main.tf`, lock-файлы root Terraform, `deployment/kubernetes/{base/frontend,base/jobs,benchmark-gpu,airflow-values}.yaml`, `deployment/monitoring/{metrics,prometheus-values,webhook-values}.yaml`, `deployment/monitoring/dashboard.json`.
- Артефакты — `reports/`, `docs/screenshots/`, README и четыре документа в `docs/`. Правила исключения локальных данных и ключей настроены в `.gitignore` и `.dockerignore`.

## Проверки локального стенда

- Оба overlay и CRD мониторинга прошли серверную валидацию. API ответил через Traefik по TLS с локальным сертификатом. Metrics Server передал CPU-метрики HPA. У frontend выполнены rollout и откат на предыдущую ревизию. При отдельной проверке API намеренно задан неверный путь probe. За короткий таймаут Kubernetes не зарегистрировал ревизию для `rollout undo`, после восстановления пути API вернулся в состояние 2/2. [Манифесты](../reports/kubernetes_validation.txt) · [Откат frontend](../reports/kubernetes_frontend_rollback.txt) · [Проба API](../reports/kubernetes_rollback.txt)
- Prometheus обработал метрики двух pod API. Alertmanager получил правило `CreditQaTest`. Loki вернул записи фактических предсказаний через Ingress. Evidently сравнил reference и current. ROC-AUC current равен 0.76984, PSI вероятности — 0.00730. [Проверка мониторинга](../reports/monitoring_validation.json) · [Отчёт Evidently](../reports/evidently_summary.json)
- В штатном сценарии lifecycle сохранил кандидата в отдельной версии и оставил v1 champion. В отрицательном сценарии кандидат обучался одну эпоху на сокращённой исторической выборке UCI с добавлением recent train. Кандидат не прошёл проверки на fixed validation и recent holdout. [Штатный запуск](../reports/retraining_uci.json) · [Отказ quality gate](../reports/retraining_gate.json)
- Для DAG выполнен ручной `airflow dags test` в Kind. Проверен результат в S3 и сохранены строки запуска pod и результата quality gate. Airflow 3.4.0 прошёл проверку миграции, запуска LocalExecutor со StatsD, импорта DAG и выполнения по расписанию. [Выполнение DAG](../reports/airflow_run.txt) · [Манифест кандидата](../reports/airflow_retraining.json)
- В образе Airflow сверены 94 фрагмента инвентаря базового слоя с обновлённой базой `dpkg`. После проверки дубликаты удалены. Обе копии установщика pip удаляются после установки и проверки зависимостей DAG. Trivy 0.77.0 просканировал системные и прикладные зависимости итогового образа. [Trivy](../reports/trivy_validation.json)

- Для trainer проверены запуск DVC с UID хоста, полный цикл на UCI и финальная проверка экспортированных ONNX-артефактов внутри Linux arm64. [DVC в trainer](../reports/trainer_dvc.txt)
