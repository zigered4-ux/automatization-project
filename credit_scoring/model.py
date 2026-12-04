from pathlib import Path

import numpy as np
import torch
from torch import nn

from credit_scoring.common import FEATURES, read_json


class CreditNet(nn.Module):
    def __init__(self, mean, scale, hidden=64):
        super().__init__()
        self.register_buffer("mean", torch.as_tensor(mean, dtype=torch.float32))
        self.register_buffer("scale", torch.as_tensor(scale, dtype=torch.float32))
        self.layers = nn.Sequential(nn.Linear(len(FEATURES), hidden), nn.ReLU(), nn.Dropout(0.1),
                                    nn.Linear(hidden, hidden // 2), nn.ReLU(), nn.Linear(hidden // 2, 1))

    def forward(self, x):
        return self.layers((x - self.mean) / self.scale).squeeze(-1)


class ProbabilityModel(nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, x):
        return torch.sigmoid(self.model(x))


def load_model(directory, device="cpu"):
    directory = Path(directory)
    info = read_json(directory / "metadata.json")
    if info["features"] != FEATURES:
        raise ValueError("Feature schema mismatch")
    model = CreditNet(np.zeros(len(FEATURES)), np.ones(len(FEATURES)), info["hidden"])
    model.load_state_dict(torch.load(directory / "model.pt", map_location="cpu", weights_only=True))
    return ProbabilityModel(model).to(device).eval()
