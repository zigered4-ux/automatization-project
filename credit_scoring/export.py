import argparse
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from credit_scoring.common import FEATURES, read_json, write_json
from credit_scoring.model import load_model
from credit_scoring.train import arrays, metrics, predict_torch


def ort_session(path, threads=1, providers=None, strict_cuda=False):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    if strict_cuda:
        options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
    session = ort.InferenceSession(str(path), sess_options=options, providers=providers or ["CPUExecutionProvider"])
    if strict_cuda:
        session.disable_fallback()
        if session.get_providers()[0] != "CUDAExecutionProvider":
            raise RuntimeError("CUDA Execution Provider was not initialized")
    return session


def compare_engines(directory, frame):
    directory = Path(directory)
    x, y = arrays(frame)
    p = predict_torch(directory, x)
    fp32 = ort_session(directory / "model.onnx").run(None, {"features": x})[0]
    int8 = ort_session(directory / "model.int8.onnx").run(None, {"features": x})[0]
    np.testing.assert_allclose(p, fp32, rtol=1e-4, atol=1e-5)
    native, quant = metrics(y, p), metrics(y, int8)
    error = float(np.max(np.abs(p - int8)))
    auc_drop = native["roc_auc"] - quant["roc_auc"]
    return {"native": native, "onnx_fp32": metrics(y, fp32), "onnx_int8": quant,
            "max_fp32_error": float(np.max(np.abs(p - fp32))), "max_int8_error": error,
            "auc_drop": float(auc_drop)}


def validate_conversion(directory, validation):
    directory = Path(directory)
    result = compare_engines(directory, validation)
    if result["max_int8_error"] > 0.08 or result["auc_drop"] > 0.02:
        raise ValueError(f"Quantization quality gate failed: {result}")
    fp32_size = (directory / "model.onnx").stat().st_size
    int8_size = (directory / "model.int8.onnx").stat().st_size
    return {**result, "fp32_bytes": fp32_size, "int8_bytes": int8_size,
            "size_reduction_percent": 100 * (1 - int8_size / fp32_size), "validation_rows": len(validation)}


def export_version(directory, validation, test=None):
    import onnx
    from onnxruntime.quantization import QuantType, quantize_dynamic
    directory = Path(directory)
    model = load_model(directory)
    path = directory / "model.onnx"
    torch.onnx.export(model, (torch.zeros(2, len(FEATURES)),), str(path), input_names=["features"],
                      output_names=["probability"], dynamic_axes={"features": {0: "batch"},
                                                                   "probability": {0: "batch"}},
                      opset_version=17, dynamo=False)
    onnx.checker.check_model(onnx.load(path))
    quantize_dynamic(str(path), str(directory / "model.int8.onnx"), weight_type=QuantType.QInt8,
                     op_types_to_quantize=["MatMul", "Gemm"])
    quantized = onnx.load(directory / "model.int8.onnx")
    onnx.checker.check_model(quantized)
    if not any(node.op_type in ("MatMulInteger", "QLinearMatMul", "DynamicQuantizeLinear") for node in quantized.graph.node):
        raise ValueError("INT8 quantization did not change the graph")
    result = validate_conversion(directory, validation)
    if test is not None:
        result["test"] = {"rows": len(test), **compare_engines(directory, test)}
    info = read_json(directory / "metadata.json")
    info["serving_file"] = "model.int8.onnx" if result["int8_bytes"] < result["fp32_bytes"] else "model.onnx"
    write_json(directory / "metadata.json", info)
    write_json(directory / "conversion.json", result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", default="models/registry")
    parser.add_argument("--validation", default="data/processed/validation.csv")
    parser.add_argument("--test", help="Independent test split for reporting")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--output-registry", help="Copy training artifacts before export")
    args = parser.parse_args()
    registry = Path(args.registry)
    if args.output_registry:
        output = Path(args.output_registry)
        if output.resolve() == registry.resolve():
            raise ValueError("Output registry must differ from input")
        if output.exists():
            shutil.rmtree(output)
        shutil.copytree(registry, output)
        registry = output
    val = pd.read_csv(args.validation)
    test = pd.read_csv(args.test) if args.test else None
    manifest = read_json(registry / "manifest.json")
    for version in {manifest["champion"], manifest.get("challenger")} - {None}:
        directory = registry / "versions" / version
        result = validate_conversion(directory, val) if args.validate_only else export_version(directory, val, test)
        if args.validate_only and test is not None:
            result["test"] = {"rows": len(test), **compare_engines(directory, test)}
        print(version, result)


if __name__ == "__main__":
    main()
