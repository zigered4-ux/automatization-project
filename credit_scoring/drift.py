import argparse
import io
import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

from credit_scoring.common import FEATURES, TARGET, Storage, digest, write_json
from credit_scoring.data import validate_frame
from credit_scoring.serving import Predictor
from credit_scoring.train import metrics


def psi(reference, current):
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, 11)))
    if len(edges) <= 2:
        categories = np.union1d(reference, current)
        p = np.array([(reference == c).mean() for c in categories])
        q = np.array([(current == c).mean() for c in categories])
    else:
        edges = np.concatenate(([-np.inf], edges[1:-1], [np.inf]))
        p = np.histogram(reference, edges)[0] / len(reference)
        q = np.histogram(current, edges)[0] / len(current)
    p, q = np.clip(p, 1e-6, None), np.clip(q, 1e-6, None)
    return float(np.sum((q - p) * np.log(q / p)))


def read_frame(storage, key):
    return pd.read_csv(io.BytesIO(storage.get(key)))


def enough_labels(df):
    return TARGET in df.columns and len(df) >= 100 and df[TARGET].isin([0, 1]).all() and df[TARGET].value_counts().min() >= 20 and df[TARGET].nunique() == 2


def performance(reference, current, ref_p, cur_p):
    if not (enough_labels(reference) and enough_labels(current)):
        return {"labels_available": False, "performance_decay": None, "concept_drift_signal": None,
                "reference": None, "current": None, "auc_drop": None, "brier_increase": None,
                "max_score_bin_default_rate_change": None, "comparable_bins": 0}
    ref = metrics(reference[TARGET].to_numpy(), ref_p)
    cur = metrics(current[TARGET].to_numpy(), cur_p)
    changes = []
    edges = np.linspace(0, 1, 6)
    for lo, hi in zip(edges[:-1], edges[1:]):
        a = (ref_p >= lo) & ((ref_p < hi) if hi < 1 else (ref_p <= hi))
        b = (cur_p >= lo) & ((cur_p < hi) if hi < 1 else (cur_p <= hi))
        if a.sum() >= 30 and b.sum() >= 30:
            changes.append(abs(reference.loc[a, TARGET].mean() - current.loc[b, TARGET].mean()))
    auc_drop = ref["roc_auc"] - cur["roc_auc"]
    brier_increase = cur["brier"] - ref["brier"]
    max_change = float(max(changes)) if changes else None
    return {"labels_available": True, "performance_decay": bool(auc_drop > 0.05 or brier_increase > 0.03),
            "concept_drift_signal": bool(max_change > 0.15) if changes else None,
            "reference": ref, "current": cur, "auc_drop": auc_drop, "brier_increase": brier_increase,
            "max_score_bin_default_rate_change": max_change, "comparable_bins": len(changes)}


def monitor(storage_uri, output="reports/drift", engine="onnx", skip_evidently=False):
    storage = Storage(storage_uri)
    reference = read_frame(storage, "data/validation.csv")
    current_bytes = storage.get("data/current.csv")
    current = pd.read_csv(io.BytesIO(current_bytes))
    ref_x = validate_frame(reference, False)
    drift_ref = validate_frame(read_frame(storage, "data/reference.csv"), False)
    cur_x = validate_frame(current, False)
    if len(cur_x) < 100:
        raise ValueError("At least 100 current rows are required")
    version = storage.get_json("registry/manifest.json")["champion"]
    predictor = Predictor(Storage(storage_uri.rstrip("/") + "/registry"), version, engine)
    ref_p, cur_p = [predictor.predict(frame.to_numpy(np.float32)) for frame in (ref_x, cur_x)]
    psi_by_feature = {name: psi(drift_ref[name].to_numpy(), cur_x[name].to_numpy()) for name in FEATURES}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    drift_share = sum(value > 0.2 for value in psi_by_feature.values()) / len(FEATURES)
    evidently_result = None
    if not skip_evidently:
        from evidently import ColumnMapping
        from evidently.metrics import DatasetDriftMetric, DataDriftTable
        from evidently.report import Report
        categorical = ["SEX", "EDUCATION", "MARRIAGE"] + ["PAY_0"] + [f"PAY_{i}" for i in range(2, 7)]
        mapping = ColumnMapping(target=None, prediction=None, categorical_features=categorical,
                                numerical_features=[name for name in FEATURES if name not in categorical])
        report = Report(metrics=[DatasetDriftMetric(drift_share=0.3), DataDriftTable()])
        report.run(reference_data=drift_ref, current_data=cur_x, column_mapping=mapping)
        report.save_html(str(output / "data_drift.html"))
        evidently_result = report.as_dict()["metrics"][0]["result"]
        storage.put("reports/data_drift.html", (output / "data_drift.html").read_bytes())
    data_drift = bool(evidently_result["dataset_drift"]) if evidently_result is not None else drift_share >= 0.3
    result = {"version": version, "source": predictor.info["source"], "current_sha256": digest(current_bytes),
              "reference_rows": len(drift_ref), "performance_reference_rows": len(reference), "current_rows": len(current), "data_drift": data_drift,
              "drift_method": "evidently" if evidently_result is not None else "psi_offline",
              "drift_share": float(evidently_result["share_of_drifted_columns"]) if evidently_result is not None else drift_share,
              "psi_by_feature": psi_by_feature, "prediction_psi": psi(ref_p, cur_p),
              **performance(reference, current, ref_p, cur_p)}
    write_json(output / "summary.json", result)
    storage.put_json("reports/drift_summary.json", result)
    print(json.dumps({"event": "drift_report", **{k: result[k] for k in ("version", "data_drift", "performance_decay", "concept_drift_signal")}}))
    return result


def push_metrics(result, gateway):
    registry = CollectorRegistry()
    values = {"data_drift": int(result["data_drift"]), "drift_share": result["drift_share"],
              "prediction_psi": result["prediction_psi"], "labels_available": int(result["labels_available"]),
              "concept_signal_available": int(result["concept_drift_signal"] is not None)}
    if result["labels_available"]:
        values.update({"performance_decay": int(result["performance_decay"]), "auc_drop": result["auc_drop"],
                       "current_auc": result["current"]["roc_auc"], "brier_increase": result["brier_increase"]})
    if result["concept_drift_signal"] is not None:
        values["concept_drift_signal"] = int(result["concept_drift_signal"])
    for name, value in values.items():
        Gauge("credit_monitor_" + name, name, registry=registry).set(value)
    push_to_gateway(gateway, job="credit-drift", registry=registry)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage", default=os.getenv("STORAGE_URI", "runtime"))
    parser.add_argument("--output", default="reports/drift")
    parser.add_argument("--engine", choices=["onnx", "torch"], default="onnx")
    parser.add_argument("--skip-evidently", action="store_true")
    args = parser.parse_args()
    result = monitor(args.storage, args.output, args.engine, args.skip_evidently)
    if os.getenv("PUSHGATEWAY_URL"):
        push_metrics(result, os.environ["PUSHGATEWAY_URL"])


if __name__ == "__main__":
    main()
