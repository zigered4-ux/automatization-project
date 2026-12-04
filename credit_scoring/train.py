import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import accuracy_score, average_precision_score, brier_score_loss, f1_score, precision_score, recall_score, roc_auc_score
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from credit_scoring.common import FEATURES, TARGET, read_json, write_json
from credit_scoring.data import validate_frame
from credit_scoring.model import CreditNet


def arrays(df):
    return df[FEATURES].to_numpy(dtype=np.float32), df[TARGET].to_numpy(dtype=np.float32)


def metrics(y, p):
    pred = p >= 0.5
    return {"roc_auc": float(roc_auc_score(y, p)), "pr_auc": float(average_precision_score(y, p)),
            "precision": float(precision_score(y, pred, zero_division=0)),
            "recall": float(recall_score(y, pred, zero_division=0)),
            "f1": float(f1_score(y, pred, zero_division=0)), "accuracy": float(accuracy_score(y, pred)),
            "brier": float(brier_score_loss(y, p))}


def fit(train, validation, output, version, source, epochs=20, hidden=64, seed=42, device="cpu"):
    torch.manual_seed(seed)
    torch.set_num_threads(2)
    x, y = arrays(validate_frame(train))
    xv, yv = arrays(validate_frame(validation))
    scale = x.std(axis=0)
    scale[scale < 1e-6] = 1
    model = CreditNet(x.mean(axis=0), scale, hidden).to(device)
    loader = DataLoader(TensorDataset(torch.from_numpy(x), torch.from_numpy(y)), batch_size=256,
                        shuffle=True, generator=torch.Generator().manual_seed(seed))
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.001)
    criterion = nn.BCEWithLogitsLoss()
    best = -1.0
    history = []
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for epoch in range(epochs):
        model.train()
        loss_sum = 0.0
        for xb, yb in loader:
            xb, yb = xb.to(device), yb.to(device)
            optimizer.zero_grad()
            loss = criterion(model(xb), yb)
            loss.backward()
            optimizer.step()
            loss_sum += loss.item() * len(xb)
        model.eval()
        with torch.inference_mode():
            p = torch.sigmoid(model(torch.from_numpy(xv).to(device))).cpu().numpy()
        score = roc_auc_score(yv, p)
        history.append({"epoch": epoch + 1, "loss": loss_sum / len(x), "validation_roc_auc": float(score)})
        if score > best:
            best = score
            torch.save(model.state_dict(), output / "model.pt")
    info = {"version": version, "features": FEATURES, "hidden": hidden, "source": source,
            "seed": seed, "epochs": epochs, "batch_size": loader.batch_size, "optimizer": "AdamW",
            "learning_rate": optimizer.defaults["lr"], "weight_decay": optimizer.defaults["weight_decay"],
            "train_rows": len(x), "validation_roc_auc": float(best)}
    write_json(output / "metadata.json", info)
    write_json(output / "history.json", history)
    return info


def predict_torch(directory, x, device="cpu"):
    from credit_scoring.model import load_model
    model = load_model(directory, device)
    with torch.inference_mode():
        return model(torch.from_numpy(x).to(device)).cpu().numpy()


def initial(data, registry, epochs, device):
    data, registry = Path(data), Path(registry)
    source = read_json(data / "metadata.json")["source"]
    train, val, test = [pd.read_csv(data / f"{name}.csv") for name in ("train", "validation", "test")]
    xt, yt = arrays(test)
    for version, hidden, seed in [("v1", 64, 42), ("v2", 96, 43)]:
        directory = registry / "versions" / version
        info = fit(train, val, directory, version, source, epochs, hidden, seed, device)
        info["test_metrics"] = metrics(yt, predict_torch(directory, xt, device))
        write_json(directory / "metadata.json", info)
    write_json(registry / "manifest.json", {"champion": "v1", "challenger": "v2", "challenger_percent": 0})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data/processed")
    parser.add_argument("--registry", default="models/registry")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    args = parser.parse_args()
    initial(args.data, args.registry, args.epochs, args.device)


if __name__ == "__main__":
    main()
