import argparse

import pandas as pd

from credit_scoring.common import write_json
from credit_scoring.train import metrics


def evaluate_ab(frame, min_rows=100):
    columns = ["request_id", "arm", "version", "probability", "target"]
    if not set(columns).issubset(frame.columns) or frame["request_id"].duplicated().any():
        raise ValueError("Expected unique labeled prediction records")
    if not frame["arm"].isin(["champion", "challenger"]).all() or not frame["target"].isin([0, 1]).all():
        raise ValueError("Invalid arm or target")
    if not frame["probability"].between(0, 1).all():
        raise ValueError("Invalid probability")
    result = {}
    for arm in ("champion", "challenger"):
        group = frame[frame["arm"] == arm]
        if len(group) < min_rows or group["target"].nunique() != 2 or group["version"].nunique() != 1:
            raise ValueError(f"Insufficient data or mixed versions for {arm}")
        result[arm] = {"version": str(group["version"].iloc[0]), "rows": len(group),
                       **metrics(group["target"].to_numpy(), group["probability"].to_numpy())}
    result["roc_auc_delta"] = result["challenger"]["roc_auc"] - result["champion"]["roc_auc"]
    result["brier_delta"] = result["challenger"]["brier"] - result["champion"]["brier"]
    result["note"] = "Descriptive comparison only; review sample size, uncertainty, fairness and business outcomes before promotion."
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default="reports/ab_test.json")
    args = parser.parse_args()
    write_json(args.output, evaluate_ab(pd.read_csv(args.input)))


if __name__ == "__main__":
    main()
