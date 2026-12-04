import argparse
import os
import platform
import resource
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from credit_scoring.common import FEATURES, digest, read_json, write_json
from credit_scoring.export import ort_session
from credit_scoring.model import load_model


def benchmark(directory, data, output, repeats=200, instance="local", native_only=False):
    if repeats < 200:
        raise ValueError("Benchmark needs at least 200 measured iterations")
    x = np.ascontiguousarray(pd.read_csv(data)[FEATURES].to_numpy(dtype=np.float32))
    if len(x) < 256:
        raise ValueError("Benchmark needs at least 256 rows")
    directory = Path(directory)
    filenames = {"pytorch_fp32": "model.pt", "onnx_fp32": "model.onnx", "onnx_int8": "model.int8.onnx"}
    ort_version = None
    results, skipped = [], []
    devices = [("cpu", 1), ("cpu", 2), ("cuda", 1)]
    if torch.backends.mps.is_available():
        if os.getenv("PYTORCH_ENABLE_MPS_FALLBACK") == "1":
            skipped.append("PyTorch MPS: CPU fallback is enabled")
        else:
            devices.append(("mps", 1))
    for device, threads in devices:
        if device == "cuda" and not torch.cuda.is_available():
            skipped.extend(["PyTorch CUDA: unavailable", "ONNX CUDA: unavailable on this host"])
            continue
        torch.set_num_threads(threads)
        model = load_model(directory, device)
        engines = [("pytorch_fp32", model)]
        if not native_only:
            import onnxruntime as ort
            ort_version = ort.__version__
            if device == "cpu":
                engines += [("onnx_fp32", ort_session(directory / "model.onnx", threads)),
                            ("onnx_int8", ort_session(directory / "model.int8.onnx", threads))]
            elif device == "mps":
                skipped.append("ONNX on Apple GPU: cannot guarantee GPU-only execution with CoreML")
            elif "CUDAExecutionProvider" in ort.get_available_providers():
                try:
                    session = ort_session(directory / "model.onnx", threads, ["CUDAExecutionProvider"], strict_cuda=True)
                except Exception as exc:
                    skipped.append(f"ONNX CUDA: strict CUDA session failed: {exc}")
                else:
                    engines += [("onnx_fp32", session)]
            else:
                skipped.append("ONNX CUDA: unavailable")
        for name, engine in engines:
            for size in (1, 32, 256):
                batch = x[:size]
                tensor = torch.from_numpy(batch)

                def run():
                    if name.startswith("pytorch"):
                        with torch.inference_mode():
                            engine(tensor.to(device)).cpu().numpy()
                        if device == "cuda":
                            torch.cuda.synchronize()
                        elif device == "mps":
                            torch.mps.synchronize()
                    else:
                        engine.run(None, {"features": batch})

                for _ in range(20):
                    run()
                times = []
                for _ in range(repeats):
                    start = time.perf_counter()
                    run()
                    times.append(time.perf_counter() - start)
                results.append({"instance": instance, "device": device, "threads": threads,
                                "engine": name, "batch": size, "warmup": 20, "repeats": repeats,
                                "model_bytes": (directory / filenames[name]).stat().st_size,
                                "provider": (engine.get_providers()[0] if name.startswith("onnx") else device),
                                "p50_ms": float(np.percentile(times, 50) * 1000),
                                "p95_ms": float(np.percentile(times, 95) * 1000),
                                "rows_per_second": float(size * repeats / sum(times))})
    if native_only:
        skipped.append("ONNX benchmark explicitly disabled")
    peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if platform.system() != "Darwin":
        peak_rss *= 1024
    result = {"platform": platform.platform(), "processor": platform.processor(), "logical_cpus": os.cpu_count(),
              "peak_process_rss_bytes": peak_rss,
              "versions": {"python": platform.python_version(), "torch": torch.__version__,
                           "onnxruntime": ort_version, "numpy": np.__version__, "pandas": pd.__version__},
              "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
              "mps": any(row["device"] == "mps" for row in results),
              "cuda": torch.version.cuda,
              "test_csv_sha256": digest(Path(data).read_bytes()),
              "weights_sha256": digest((directory / filenames["pytorch_fp32"]).read_bytes()),
              "model": read_json(directory / "metadata.json"), "skipped": skipped, "results": results}
    if not native_only:
        result["conversion"] = read_json(directory / "conversion.json")
    write_json(output, result)
    pd.DataFrame(results).to_csv(Path(output).with_suffix(".csv"), index=False)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="models/serving/versions/v1")
    parser.add_argument("--data", default="data/processed/test.csv")
    parser.add_argument("--output", default="reports/benchmark.json")
    parser.add_argument("--repeats", type=int, default=200)
    parser.add_argument("--instance", default="local")
    parser.add_argument("--native-only", action="store_true")
    args = parser.parse_args()
    benchmark(args.model, args.data, args.output, args.repeats, args.instance, args.native_only)


if __name__ == "__main__":
    main()
