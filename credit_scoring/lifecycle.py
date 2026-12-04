import argparse
import io
import json
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from credit_scoring.common import FEATURES, TARGET, Storage, digest, read_json, write_json
from credit_scoring.data import feature_groups, validate_frame
from credit_scoring.drift import enough_labels, monitor, read_frame
from credit_scoring.export import export_version
from credit_scoring.serving import Predictor, check_manifest
from credit_scoring.train import arrays, fit, metrics


def upload_version(storage, directory, version):
    for file in Path(directory).iterdir():
        if file.is_file():
            storage.put(f"registry/versions/{version}/{file.name}", file.read_bytes())


def bootstrap(uri, data, registry, allow_native=False):
    storage = Storage(uri)
    try:
        storage.get("registry/manifest.json")
    except FileNotFoundError:
        pass
    except Exception as exc:
        if getattr(exc, "response", {}).get("Error", {}).get("Code") not in ("NoSuchKey", "404", "NotFound"):
            raise
    else:
        raise ValueError("Registry already initialized; do not overwrite published versions")
    registry = Path(registry)
    manifest = check_manifest(read_json(registry / "manifest.json"))
    for version in {manifest["champion"], manifest.get("challenger")} - {None}:
        directory = registry / "versions" / version
        if not allow_native and not (directory / "conversion.json").exists():
            raise ValueError("Export and validate ONNX before publishing")
        upload_version(storage, directory, version)
    for file in Path(data).glob("*.csv"):
        storage.put(f"data/{file.name}", file.read_bytes())
    storage.put("data/metadata.json", (Path(data) / "metadata.json").read_bytes())
    storage.put_json("registry/manifest.json", manifest)


def set_experiment(uri, percent):
    storage = Storage(uri)
    manifest = storage.get_json("registry/manifest.json")
    manifest["challenger_percent"] = percent
    storage.put_json("registry/manifest.json", check_manifest(manifest))
    return manifest


def promote(uri, expected_version):
    storage = Storage(uri)
    manifest = check_manifest(storage.get_json("registry/manifest.json"))
    if manifest.get("challenger") != expected_version or expected_version is None:
        raise ValueError("Candidate changed or missing; review the experiment again")
    updated = {**manifest, "champion": expected_version, "challenger": manifest["champion"], "challenger_percent": 0}
    storage.put_json("registry/manifest.json", updated)
    return updated


def should_retrain(result, manifest, min_new_rows=1000):
    if not result["labels_available"] or result["current_sha256"] == manifest.get("last_evaluated_sha256"):
        return False
    return bool(result["data_drift"] or result["performance_decay"] or result["concept_drift_signal"] or result["current_rows"] >= min_new_rows)


def evaluate_gate(champion, candidate, frame):
    x, y = arrays(frame)
    old, new = metrics(y, champion.predict(x)), metrics(y, candidate.predict(x))
    accepted = new["roc_auc"] >= old["roc_auc"] - 0.02 and new["brier"] <= old["brier"] + 0.02
    return {"champion": old, "candidate": new, "accepted": bool(accepted)}


def retrain(uri, epochs=20, min_new_rows=1000, pushgateway=None):
    storage = Storage(uri)
    with tempfile.TemporaryDirectory() as monitor_dir:
        result = monitor(uri, output=monitor_dir)
    if pushgateway:
        from credit_scoring.drift import push_metrics
        push_metrics(result, pushgateway)
    manifest = check_manifest(storage.get_json("registry/manifest.json"))
    if not should_retrain(result, manifest, min_new_rows):
        return {"status": "skipped", "reason": "no new labeled data or no trigger"}
    if manifest["challenger_percent"] > 0:
        return {"status": "skipped", "reason": "experiment in progress"}
    current_bytes = storage.get("data/current.csv")
    if digest(current_bytes) != result["current_sha256"] or manifest["champion"] != result["version"]:
        raise RuntimeError("Data or champion changed during monitoring; retry")
    current = validate_frame(pd.read_csv(io.BytesIO(current_bytes)))
    train = validate_frame(read_frame(storage, "data/train.csv"))
    fixed_val = validate_frame(read_frame(storage, "data/validation.csv"))
    groups = feature_groups(current)
    representatives = current.loc[groups.drop_duplicates().index]
    _, selected = train_test_split(representatives, test_size=0.3, random_state=42,
                                   stratify=representatives[TARGET])
    holdout = groups.isin(groups.loc[selected.index])
    recent_train, recent_val = current.loc[~holdout], current.loc[holdout]
    version = "v-" + digest((manifest["champion"] + result["current_sha256"]).encode())[:20]
    source = storage.get_json("data/metadata.json")["source"]
    registry = Storage(uri.rstrip("/") + "/registry")
    champion = Predictor(registry, manifest["champion"])
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp) / "registry" / "versions" / version
        fit(pd.concat([train, recent_train], ignore_index=True), fixed_val, directory, version, source, epochs)
        export_version(directory, fixed_val)
        candidate = Predictor(Storage(str(Path(temp) / "registry")), version)
        fixed = evaluate_gate(champion, candidate, fixed_val)
        recent = evaluate_gate(champion, candidate, recent_val)
        accepted = fixed["accepted"] and recent["accepted"]
        evaluation = {"version": version, "status": "accepted" if accepted else "rejected",
                      "fixed_validation": fixed, "recent_holdout": recent, "current_sha256": result["current_sha256"]}
        storage.put_json(f"reports/retraining/{version}.json", evaluation)
        if storage.get_json("registry/manifest.json") != manifest:
            raise RuntimeError("Registry changed during training; retry")
        if accepted:
            upload_version(storage, directory, version)
            manifest.update(challenger=version, challenger_percent=0)
        manifest["last_evaluated_sha256"] = result["current_sha256"]
        storage.put_json("registry/manifest.json", check_manifest(manifest))
    return evaluation


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--storage", default=os.getenv("STORAGE_URI", "runtime"))
    commands = parser.add_subparsers(dest="command", required=True)
    boot = commands.add_parser("bootstrap")
    boot.add_argument("--data", default="data/processed")
    boot.add_argument("--registry", default="models/registry")
    boot.add_argument("--allow-native", action="store_true", help="Offline smoke test only")
    exp = commands.add_parser("experiment")
    exp.add_argument("--percent", type=int, required=True)
    prom = commands.add_parser("promote")
    prom.add_argument("--version", required=True)
    run = commands.add_parser("retrain")
    run.add_argument("--epochs", type=int, default=20)
    run.add_argument("--min-new-rows", type=int, default=1000)
    args = parser.parse_args()
    if args.command == "bootstrap":
        bootstrap(args.storage, args.data, args.registry, args.allow_native)
        result = {"status": "initialized"}
    elif args.command == "experiment":
        result = set_experiment(args.storage, args.percent)
    elif args.command == "promote":
        result = promote(args.storage, args.version)
    else:
        result = retrain(args.storage, args.epochs, args.min_new_rows, os.getenv("PUSHGATEWAY_URL"))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
