import logging
import re
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from credit_scoring.common import FEATURES, Storage, digest


def valid_version(version):
    return isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", version) is not None


def check_manifest(manifest):
    champion, challenger = manifest["champion"], manifest.get("challenger")
    percent = manifest["challenger_percent"]
    if not valid_version(champion) or (challenger is not None and not valid_version(challenger)):
        raise ValueError("Invalid model version")
    if not isinstance(percent, int) or not 0 <= percent <= 100 or (percent and not challenger):
        raise ValueError("Invalid experiment weight")
    if champion == challenger:
        raise ValueError("Champion and challenger must differ")
    return manifest


def choose_arm(customer_key, manifest):
    check_manifest(manifest)
    experiment = f'{manifest["champion"]}:{manifest.get("challenger")}:{customer_key}'
    bucket = int(digest(experiment.encode())[:16], 16) % 100
    return "challenger" if bucket < manifest["challenger_percent"] else "champion"


class Predictor:
    def __init__(self, storage, version, engine="onnx", threads=1):
        prefix = f"versions/{version}"
        self.info = storage.get_json(f"{prefix}/metadata.json")
        if self.info["features"] != FEATURES or self.info["version"] != version:
            raise ValueError("Model schema/version mismatch")
        self.engine = engine
        if engine == "onnx":
            import onnxruntime as ort
            file = self.info["serving_file"]
            if file not in ("model.onnx", "model.int8.onnx"):
                raise ValueError("Invalid model file")
            options = ort.SessionOptions()
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
            self.model = ort.InferenceSession(storage.get(f"{prefix}/{file}"), sess_options=options,
                                              providers=["CPUExecutionProvider"])
        elif engine == "torch":
            import torch
            from credit_scoring.model import load_model
            torch.set_num_threads(threads)
            with tempfile.TemporaryDirectory() as directory:
                for name in ("metadata.json", "model.pt"):
                    (Path(directory) / name).write_bytes(storage.get(f"{prefix}/{name}"))
                self.model = load_model(directory)
        else:
            raise ValueError("Unknown engine")
        self.predict(np.zeros((1, len(FEATURES)), dtype=np.float32))

    def predict(self, x):
        x = np.asarray(x, dtype=np.float32)
        if x.ndim != 2 or x.shape[1] != len(FEATURES) or not np.isfinite(x).all():
            raise ValueError("Invalid feature matrix")
        if self.engine == "onnx":
            result = self.model.run(["probability"], {"features": x})[0]
        else:
            import torch
            with torch.inference_mode():
                result = self.model(torch.from_numpy(x)).numpy()
        if result.shape != (len(x),) or not np.isfinite(result).all() or np.any((result < 0) | (result > 1)):
            raise ValueError("Invalid model output")
        return result


class Registry:
    def __init__(self, uri, engine="onnx", refresh_seconds=60, threads=1):
        self.storage = Storage(uri)
        self.engine = engine
        self.refresh_seconds = refresh_seconds
        self.threads = threads
        self.lock = threading.Lock()
        self.manifest = None
        self.models = {}
        self.last_check = 0.0
        self.refresh(force=True)

    def refresh(self, force=False):
        with self.lock:
            if not force and time.monotonic() - self.last_check < self.refresh_seconds:
                return
            self.last_check = time.monotonic()
            try:
                manifest = check_manifest(self.storage.get_json("manifest.json"))
                versions = {manifest["champion"], manifest.get("challenger")} - {None}
                models = {v: self.models[v] if v in self.models else Predictor(self.storage, v, self.engine, self.threads)
                          for v in versions}
                self.models, self.manifest = models, manifest
            except Exception:
                if self.manifest is None:
                    raise
                logging.exception("Registry refresh failed; keeping previous models")

    def predict(self, customer_key, x):
        self.refresh()
        with self.lock:
            arm = choose_arm(customer_key, self.manifest)
            version = self.manifest[arm]
            model = self.models[version]
        return float(model.predict(x)[0]), version, arm
