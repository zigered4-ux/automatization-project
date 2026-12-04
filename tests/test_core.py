import json

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from credit_scoring.ab_test import evaluate_ab
from credit_scoring.api import create_app
from credit_scoring.common import FEATURES, TARGET, Storage, read_json
from credit_scoring.data import prepare, synthetic, validate_frame
from credit_scoring.drift import performance, psi
from credit_scoring.lifecycle import bootstrap, set_experiment, should_retrain
from credit_scoring.serving import Registry, check_manifest, choose_arm
from credit_scoring.train import initial


@pytest.fixture(scope="session")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("credit")
    data, registry, runtime = root / "data", root / "registry", root / "runtime"
    prepare("synthetic", data, rows=1600)
    initial(data, registry, 3, "cpu")
    bootstrap(str(runtime), data, registry, allow_native=True)
    return data, registry, runtime


def test_schema():
    frame = synthetic(200)
    assert len(FEATURES) == 23 and list(frame.columns) == FEATURES + [TARGET]
    with pytest.raises(ValueError):
        validate_frame(frame.drop(columns=["AGE"]))
    frame.loc[0, "AGE"] = np.nan
    with pytest.raises(ValueError):
        validate_frame(frame)


def test_splits(project):
    data, _, _ = project
    info = read_json(data / "metadata.json")
    assert sum(info["splits"][name] for name in ("train", "validation", "test", "current")) == info["rows"]
    assert info["source"] == "synthetic"


def test_duplicate_features_stay_together(tmp_path):
    frame = synthetic(600)
    repeated = frame.iloc[:50].copy()
    repeated[TARGET] = 1 - repeated[TARGET]
    path = tmp_path / "input.csv"
    pd.concat([frame, repeated]).to_csv(path, index=False)
    splits = prepare("uci", tmp_path / "splits", input_path=path)
    combined = pd.concat({key: splits[key] for key in ("train", "validation", "test", "current")})
    assert len(combined) == 650
    assert not combined.reset_index().groupby(FEATURES)["level_0"].nunique().gt(1).any()


def test_deterministic_ab():
    manifest = {"champion": "v1", "challenger": "v2", "challenger_percent": 50}
    assert choose_arm("customer", manifest) == choose_arm("customer", manifest)
    fraction = sum(choose_arm(str(i), manifest) == "challenger" for i in range(2000)) / 2000
    assert 0.45 < fraction < 0.55
    with pytest.raises(ValueError):
        check_manifest({**manifest, "champion": "../unsafe"})


def test_api(project):
    _, registry, _ = project
    app = create_app(str(registry), "torch", "key")
    row = synthetic(5)[FEATURES].iloc[0].to_dict()
    body = {"customer_key": "test", "features": row}
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 200
        assert client.post("/api/predict", json=body).status_code == 401
        response = client.post("/api/predict", json=body, headers={"X-API-Key": "key"})
        assert response.status_code == 200
        assert 0 <= response.json()["probability"] <= 1 and response.json()["version"] == "v1"
        assert client.post("/api/predict", json={**body, "features": {"AGE": 35}}, headers={"X-API-Key": "key"}).status_code == 422
        assert client.post("/api/predict", json=body, headers=[(b"X-API-Key", b"\xe9")]).status_code == 401
        invalid = json.dumps({**body, "features": {**row, "AGE": float("nan")}})
        assert client.post("/api/predict", content=invalid, headers={"X-API-Key": "key", "Content-Type": "application/json"}).status_code == 422
        assert 'credit_predictions_total{arm="champion",version="v1"}' in client.get("/metrics").text


def test_registry_reload(project):
    _, _, runtime = project
    registry = Registry(str(runtime / "registry"), "torch", refresh_seconds=0)
    storage = Storage(str(runtime))
    manifest = storage.get_json("registry/manifest.json")
    try:
        set_experiment(str(runtime), 100)
        x = synthetic(1)[FEATURES].to_numpy(np.float32)
        assert registry.predict("a", x)[1:] == ("v2", "challenger")
        storage.put_json("registry/manifest.json", {**manifest, "champion": "missing"})
        assert registry.predict("a", x)[1] == "v2"
    finally:
        storage.put_json("registry/manifest.json", manifest)


def test_psi_and_labels():
    x = np.arange(1000)
    assert psi(x, x) == pytest.approx(0)
    assert psi(x, x + 1000) > 0.2
    ref = synthetic(300)
    p = np.linspace(0.01, 0.99, len(ref))
    result = performance(ref, ref.drop(columns=[TARGET]), p, p)
    assert result["performance_decay"] is None and not result["labels_available"]
    assert performance(ref, ref, p, p)["auc_drop"] == pytest.approx(0)


def test_retrain_trigger():
    result = {"labels_available": True, "current_sha256": "a", "data_drift": True, "performance_decay": False,
              "concept_drift_signal": False, "current_rows": 200}
    assert should_retrain(result, {})
    assert not should_retrain(result, {"last_evaluated_sha256": "a"})
    assert not should_retrain({**result, "labels_available": False}, {})
    assert should_retrain({**result, "data_drift": False, "current_rows": 1200}, {})


def test_ab_metrics():
    frame = pd.DataFrame([{"request_id": f"{arm}-{i}", "arm": arm, "version": version,
                           "probability": 0.1 if i % 2 == 0 else 0.9, "target": i % 2}
                          for arm, version in [("champion", "v1"), ("challenger", "v2")] for i in range(120)])
    assert evaluate_ab(frame)["roc_auc_delta"] == pytest.approx(0)
    with pytest.raises(ValueError):
        evaluate_ab(frame.iloc[:10])


def test_onnx_conversion(project):
    pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    from credit_scoring.export import export_version
    data, registry, _ = project
    result = export_version(registry / "versions/v1", pd.read_csv(data / "validation.csv"))
    assert result["max_fp32_error"] < 1e-4
    assert result["auc_drop"] <= 0.02
    export_version(registry / "versions/v2", pd.read_csv(data / "validation.csv"))
    with TestClient(create_app(str(registry), "onnx", "")) as client:
        assert client.get("/health/ready").status_code == 200


def test_evidently_report(project, tmp_path):
    pytest.importorskip("evidently")
    from credit_scoring.drift import monitor
    _, _, runtime = project
    result = monitor(str(runtime), output=tmp_path / "drift", engine="torch")
    assert result["drift_method"] == "evidently"
    assert (tmp_path / "drift/data_drift.html").is_file()
    assert 0 <= result["drift_share"] <= 1


def test_full_retraining(tmp_path):
    pytest.importorskip("onnx")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("evidently")
    from credit_scoring.export import export_version
    from credit_scoring.lifecycle import retrain
    data, registry, runtime = tmp_path / "data", tmp_path / "registry", tmp_path / "runtime"
    prepare("synthetic", data, rows=4000)
    initial(data, registry, 3, "cpu")
    for version in ("v1", "v2"):
        export_version(registry / "versions" / version, pd.read_csv(data / "validation.csv"))
    bootstrap(str(runtime), data, registry)
    result = retrain(str(runtime), epochs=3, min_new_rows=100)
    assert result["status"] in {"accepted", "rejected"}
    manifest = Storage(str(runtime)).get_json("registry/manifest.json")
    assert manifest["champion"] == "v1" and manifest["challenger_percent"] == 0
    assert retrain(str(runtime), epochs=3, min_new_rows=100)["status"] == "skipped"
