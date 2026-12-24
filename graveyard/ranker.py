"""Stage two: a trained logistic regression re-orders candidates.

eval/train.py writes the weights to JSON, so loading a model runs no code and
every score can be broken down into the signals that produced it.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import features
from .retrieval import HybridIndex

MODEL_PATH = Path(__file__).parent / "models" / "ranker.json"


class Ranker:
    def __init__(self, mean, scale, coef, intercept: float, threshold: float):
        self.mean, self.scale, self.coef = map(np.asarray, (mean, scale, coef))
        self.intercept, self.threshold = intercept, threshold

    @classmethod
    def load(cls, path: Path = MODEL_PATH) -> "Ranker":
        saved = json.loads(Path(path).read_text())
        if saved.pop("features") != features.NAMES:
            raise ValueError("Model and code disagree on features. Re-run eval/train.py.")
        return cls(**saved)

    def contributions(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) / self.scale * self.coef

    def probability(self, x: np.ndarray) -> np.ndarray:
        return 1 / (1 + np.exp(-(self.contributions(x).sum(axis=1) + self.intercept)))

    def search(self, index: HybridIndex, query: str, paths: list[str] | None = None,
               allowed: np.ndarray | None = None) -> list[tuple[int, float, dict, list]]:
        order, signals = index.candidates(query, paths, allowed=allowed)
        if not order:
            return []
        x = features.build(index, order, signals)
        prob, parts = self.probability(x), self.contributions(x)
        out = []
        for j in np.argsort(-prob, kind="stable"):
            i = order[j]
            top = sorted(zip(features.NAMES, parts[j]), key=lambda kv: -abs(kv[1]))[:4]
            out.append((i, round(float(prob[j]), 3), {
                "words": round(float(signals["coverage"][i]), 3),
                "meaning": round(float(max(signals["sem"][i], 0)), 3),
                "files": round(float(min(signals["overlap"][i], 1)), 3),
            }, [[n, round(float(v), 2)] for n, v in top]))
        return out
