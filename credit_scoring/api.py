import json
import logging
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager

import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field, field_validator

from credit_scoring.common import FEATURES
from credit_scoring.serving import Registry

logger = logging.getLogger("uvicorn.error")


class PredictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_key: str = Field(min_length=1, max_length=128)
    features: dict[str, float]

    @field_validator("features")
    @classmethod
    def validate_features(cls, values):
        if set(values) != set(FEATURES):
            raise ValueError("Exactly 23 named features are required")
        if any(not np.isfinite(value) or abs(value) > 1e10 for value in values.values()):
            raise ValueError("Features must be finite and within supported bounds")
        return values


def create_app(registry_uri=None, engine=None, api_key=None):
    registry_uri = registry_uri or os.getenv("REGISTRY_URI", "models/registry")
    engine = engine or os.getenv("MODEL_ENGINE", "onnx")
    api_key = os.getenv("API_KEY", "") if api_key is None else api_key
    if os.getenv("APP_ENV") == "production" and not api_key:
        raise RuntimeError("API_KEY is required in production")
    metrics = CollectorRegistry()
    requests = Counter("credit_http_requests_total", "Prediction HTTP requests", ["status"], registry=metrics)
    latency = Histogram("credit_http_request_duration_seconds", "Prediction request latency", registry=metrics,
                        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1, 2, 5))
    predictions = Counter("credit_predictions_total", "Successful predictions", ["version", "arm"], registry=metrics)
    scores = Histogram("credit_default_probability", "Predicted probability of default", ["version", "arm"],
                       registry=metrics, buckets=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0))

    @asynccontextmanager
    async def lifespan(app):
        app.state.registry = Registry(registry_uri, engine, int(os.getenv("REGISTRY_REFRESH_SECONDS", "60")),
                                      int(os.getenv("MODEL_THREADS", "1")))
        yield

    app = FastAPI(title="Credit Scoring API", version="1.0", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, exc: RequestValidationError):
        errors = [{field: error[field] for field in ("type", "loc", "msg")} for error in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        if request.url.path != "/api/predict":
            return await call_next(request)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            duration = time.perf_counter() - start
            requests.labels(str(status)).inc()
            latency.observe(duration)
            logger.info(json.dumps({"event": "request", "status": status, "duration_ms": round(duration * 1000, 3)}))

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready():
        return {"status": "ready", "champion": app.state.registry.manifest["champion"]}

    @app.get("/api/schema")
    def schema():
        return {"features": FEATURES}

    @app.get("/metrics", include_in_schema=False)
    def scrape():
        return Response(generate_latest(metrics), media_type=CONTENT_TYPE_LATEST)

    @app.post("/api/predict")
    def predict(body: PredictionRequest, x_api_key: str = Header(default="")):
        if api_key and not secrets.compare_digest(x_api_key.encode(), api_key.encode()):
            raise HTTPException(401, "Invalid API key")
        x = np.array([[body.features[name] for name in FEATURES]], dtype=np.float32)
        try:
            probability, version, arm = app.state.registry.predict(body.customer_key, x)
        except Exception:
            logger.exception("Prediction failed")
            raise HTTPException(503, "Model inference unavailable")
        request_id = uuid.uuid4().hex
        predictions.labels(version, arm).inc()
        scores.labels(version, arm).observe(probability)
        result = {"request_id": request_id, "probability": probability, "prediction": int(probability >= 0.5),
                  "version": version, "arm": arm}
        logger.info(json.dumps({"event": "prediction", **result}))
        return result

    return app


app = create_app()
