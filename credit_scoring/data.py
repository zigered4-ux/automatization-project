import argparse
import hashlib
import io
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

from credit_scoring.common import FEATURES, TARGET, write_json

URL = "https://archive.ics.uci.edu/static/public/350/default+of+credit+card+clients.zip"
UCI_XLS_SHA256 = "30c6be3abd8dcfd3e6096c828bad8c2f011238620f5369220bd60cfc82700933"


def validate_frame(df, labeled=True):
    required = FEATURES + ([TARGET] if labeled else [])
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")
    result = df[required].apply(pd.to_numeric, errors="raise")
    if result.empty or not np.isfinite(result.to_numpy()).all():
        raise ValueError("Empty dataset or non-finite values")
    if labeled and not result[TARGET].isin([0, 1]).all():
        raise ValueError("Target must be binary")
    return result


def load_uci(path=None):
    if path:
        path = Path(path)
        if path.suffix.lower() == ".csv":
            df = pd.read_csv(path)
        else:
            df = pd.read_excel(path, header=1, engine="xlrd")
    else:
        with urllib.request.urlopen(URL, timeout=90) as response:
            archive_bytes = response.read()
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            workbook = archive.read("default of credit card clients.xls")
        if hashlib.sha256(workbook).hexdigest() != UCI_XLS_SHA256:
            raise ValueError("Official UCI workbook checksum changed")
        df = pd.read_excel(io.BytesIO(workbook), header=1, engine="xlrd")
    df = df.rename(columns={"default payment next month": TARGET, "default.payment.next.month": TARGET,
                            "Y": TARGET, "PAY_1": "PAY_0"})
    return validate_frame(df)


def synthetic(n=6000, seed=42):
    rng = np.random.default_rng(seed)
    limit = rng.choice(np.arange(20000, 510000, 10000), n)
    severity = rng.normal(0, 1, n)
    df = pd.DataFrame({"LIMIT_BAL": limit, "SEX": rng.integers(1, 3, n),
                       "EDUCATION": rng.integers(1, 5, n), "MARRIAGE": rng.integers(1, 4, n),
                       "AGE": rng.integers(21, 76, n)})
    for i in [0, 2, 3, 4, 5, 6]:
        df[f"PAY_{i}"] = np.clip(np.round(severity + rng.normal(0, 0.8, n)), -2, 5)
    for i in range(1, 7):
        df[f"BILL_AMT{i}"] = np.round(limit * rng.uniform(0.05, 0.95, n))
        df[f"PAY_AMT{i}"] = np.round(df[f"BILL_AMT{i}"] * rng.uniform(0, 0.2, n))
    logits = -1.55 + 1.15 * severity - 0.35 * (limit - 200000) / 150000
    df[TARGET] = rng.binomial(1, 1 / (1 + np.exp(-logits)))
    return validate_frame(df)


def feature_groups(frame):
    return pd.util.hash_pandas_object(frame[FEATURES], index=False)


def prepare(source, output, seed=42, input_path=None, rows=6000):
    df = load_uci(input_path) if source == "uci" else synthetic(rows, seed)
    group = feature_groups(df)
    representatives = df.loc[group.drop_duplicates().index]
    train, rest = train_test_split(representatives, test_size=0.4, random_state=seed,
                                   stratify=representatives[TARGET])
    validation, rest = train_test_split(rest, test_size=0.625, random_state=seed, stratify=rest[TARGET])
    test, current = train_test_split(rest, test_size=0.4, random_state=seed, stratify=rest[TARGET])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    splits = {name: df.loc[group.isin(group.loc[frame.index])]
              for name, frame in [("train", train), ("validation", validation), ("test", test), ("current", current)]}
    train = splits["train"]
    splits["reference"] = train.sample(min(len(train), 2000), random_state=seed)
    for name, frame in splits.items():
        frame.to_csv(output / f"{name}.csv", index=False)
    write_json(output / "metadata.json", {
        "source": source, "seed": seed, "rows": len(df), "features": len(FEATURES),
        "duplicate_feature_groups": int(group[group.duplicated()].nunique()),
        "splits": {name: len(frame) for name, frame in splits.items()},
        "split_default_rates": {name: float(frame[TARGET].mean()) for name, frame in splits.items()},
        "default_rate": float(df[TARGET].mean()),
        **({"workbook_sha256": UCI_XLS_SHA256, "doi": "10.24432/C55S3H"} if source == "uci" and not input_path else {}),
    })
    return splits


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["uci", "synthetic"], default="uci")
    parser.add_argument("--input", help="Local UCI XLS or CSV")
    parser.add_argument("--output", default="data/processed")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--rows", type=int, default=6000)
    args = parser.parse_args()
    prepare(args.source, args.output, args.seed, args.input, args.rows)


if __name__ == "__main__":
    main()
