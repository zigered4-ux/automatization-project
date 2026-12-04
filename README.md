# Промышленное развертывание кредитной скоринговой системы с полным MLOps-циклом

Учебный итоговый проект по автоматизации доставки и развёртывания моделей машинного обучения. Сервис оценивает вероятность дефолта по 23 признакам из набора UCI.

## Архитектура

DVC готовит данные и запускает обучение двух моделей PyTorch. Модели экспортируются в ONNX FP32 и INT8, проходят проверку качества и публикуются в реестр. Веб-интерфейс отправляет запросы в FastAPI, который выполняет инференс и распределяет трафик между версиями для A/B-теста.

GitHub Actions проверяет код и собирает контейнеры для Kubernetes. Terraform описывает инфраструктуру Yandex Cloud. Prometheus, Grafana и Loki отслеживают работу сервиса. Evidently измеряет дрифт, а Airflow проверяет условия переобучения. [Схема и контракты](docs/ARCHITECTURE.md)

## Быстрый запуск

Понадобятся Python 3.11, Git и Docker Compose v2. Выполните из корня репозитория.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
dvc repro
python -m credit_scoring.lifecycle bootstrap --registry models/serving
API_KEY=demo-key docker compose up --build -d credit-api frontend
```

Выполните `bootstrap` один раз для создания локального реестра. Для Linux без GPU см. [установку CPU-версии PyTorch](docs/RUNBOOK.md#локальное-python-окружение).

- [Интерфейс](http://127.0.0.1:8080) открывается с демонстрационным ключом `demo-key`.
- [Swagger](http://127.0.0.1:8000/docs) позволяет отправить запрос к API.

Развёртывание Kubernetes в Yandex Cloud описано в [руководстве](docs/RUNBOOK.md#развёртывание-в-yandex-cloud).

## Результаты

- На независимой тестовой выборке UCI модель v1 показала ROC-AUC **0,7715** в PyTorch и ONNX FP32 и **0,7723** в ONNX INT8. INT8 уменьшил размер моделей v1 и v2 на 39% и 54,8%. [Сравнение моделей](docs/BENCHMARK.md#качество-на-независимом-test)
- Для v1 выполнены замеры на CPU и **6 CUDA-замеров** на NVIDIA A40 для batch 1, 32 и 256. На стенде RunPod p95 ONNX FP32 для batch 1 составил 0,0132 мс на CPU и 0,1131 мс на GPU. Стартовый вариант для API — ONNX FP32 на CPU. [CUDA-бенчмарк](docs/BENCHMARK.md#cuda-на-runpod) · [Конфигурация production](docs/BENCHMARK.md#стартовая-конфигурация-production)
- Прошли **12 автоматических тестов**, проверка Kubernetes в Kind и валидация Terraform. [Итоговый отчёт](docs/VALIDATION.md) · [GitHub Actions](https://github.com/zigered4-ux/automatization-project/actions/runs/47391082876)
- Развёртывание в Yandex Cloud ещё предстоит проверить. [Статус облачной проверки](docs/VALIDATION.md)

<details>
<summary>Скриншоты интерфейса и API</summary>

![Прогноз на frontend](docs/screenshots/frontend.png)
![Ответ API в Swagger](docs/screenshots/swagger-prediction.png)

[Скриншоты остальных проверок](docs/VALIDATION.md#скриншоты)

</details>

## Документация

- [Архитектура и контракты](docs/ARCHITECTURE.md)
- [Запуск, развёртывание и эксплуатация](docs/RUNBOOK.md)
- [Метрики и бенчмарки](docs/BENCHMARK.md)
- [Проверки, ограничения и скриншоты](docs/VALIDATION.md)

Данные опубликованы I-Cheng Yeh под лицензией CC BY 4.0. [UCI Default of Credit Card Clients](https://doi.org/10.24432/C55S3H)
