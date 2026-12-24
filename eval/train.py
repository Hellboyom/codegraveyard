"""Train the second-stage ranker and test it on repositories it never saw.

    python eval/train.py ../django ../cpython ../ansible ...

For each held-out repository the model and warning threshold come only from the
others. The shipped model is then trained on all of them.
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from graveyard import dataset, features
from graveyard.gitlog import read_commits
from graveyard.ranker import MODEL_PATH
from graveyard.retrieval import HybridIndex
from graveyard.store import build, doc_text, load_records

MAX_POSITIVES, NEGATIVES = 350, 300

MODELS = {
    "logistic": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.5, max_iter=2000)),
    "boosted_trees": lambda: HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=30,
        l2_regularization=1.0, early_stopping=False, random_state=0),
}


def prepare(repo: str, work: Path) -> list[dict]:
    """Candidates and features for every query of one repository."""
    name = Path(repo).resolve().name
    db = str(work / f"{name}.db")
    build(repo, db, progress=lambda _: None)
    graves, _, _ = load_records(db)
    commits = read_commits(repo)
    pos = dataset.positives(commits)[-MAX_POSITIVES:]
    neg = dataset.negatives(commits, min(g["ended_on"] for g in graves), {c.sha for c, _ in pos}, NEGATIVES)
    held = {c.sha for c, _ in pos} | {c.sha for c in neg}
    background = [c.message for c in commits if c.sha not in held]
    index = HybridIndex([doc_text(g) for g in graves], [g["files"] for g in graves],
                        background[-40000:], [g["title"] for g in graves])
    ids = [g["id"] for g in graves]
    ended = np.array([g["ended_on"] for g in graves])
    titles = {g["id"]: dataset.scrub(g["title"]) for g in graves}
    cases = []
    for c, gold in [*pos, *[(c, set()) for c in neg]]:
        order, signals = index.candidates(dataset.scrub(c.message), list(c.files), allowed=ended < c.date)
        baseline = {}
        for mode in ("bm25", "hybrid", "full"):
            found, _ = index.candidates(dataset.scrub(c.message), list(c.files), mode=mode, allowed=ended < c.date)
            baseline[mode] = [ids[i] for i in found[:50]]
        cases.append({
            "gold": gold, "ids": [ids[i] for i in order], "x": features.build(index, order, signals),
            "baseline": baseline,
            "easy": any(dataset.scrub(c.subject) == titles.get(g) for g in gold),
        })
    print(f"  {name}: {len(graves)} reverted, {len(pos)} later attempts, {len(neg)} ordinary commits")
    return cases


def fit(kind: str, cases: list[dict]):
    use = [c for c in cases if len(c["ids"])]
    x = np.vstack([c["x"] for c in use])
    y = np.concatenate([[i in c["gold"] for i in c["ids"]] for c in use]).astype(int)
    return MODELS[kind]().fit(x, y)


def rerank(model, case) -> tuple[list[str], np.ndarray]:
    if not case["ids"]:
        return [], np.array([])
    p = model.predict_proba(case["x"])[:, 1]
    order = np.argsort(-p, kind="stable")
    return [case["ids"][j] for j in order], p[order]


def rank_metrics(lists: list[list[str]], cases: list[dict]) -> dict:
    ranks = [next((n + 1 for n, g in enumerate(l) if g in c["gold"]), None) for l, c in zip(lists, cases)]
    n = max(len(ranks), 1)
    return {"n": len(ranks),
            **{f"recall@{k}": round(sum(r is not None and r <= k for r in ranks) / n, 3) for k in (1, 3, 10)},
            "mrr": round(sum(1 / r for r in ranks if r) / n, 3)}


def gate(model, cases: list[dict], threshold: float) -> tuple[int, int, int, int]:
    """(caught, positives, false alarms, ordinary) with a top-3 warning rule."""
    caught = false = npos = nneg = 0
    for c in cases:
        ids, p = rerank(model, c)
        if c["gold"]:
            npos += 1
            caught += any(i in c["gold"] and q >= threshold for i, q in zip(ids[:3], p[:3]))
        else:
            nneg += 1
            false += bool(len(p)) and p[0] >= threshold
    return caught, npos, int(false), nneg


def choose_threshold(kind: str, train: dict[str, list]) -> float:
    """Out-of-repository probabilities, so the threshold is not tuned on fitted data."""
    tops = []
    for name in train:
        model = fit(kind, [c for other, cs in train.items() if other != name for c in cs])
        tops += [rerank(model, c)[1][0] for c in train[name] if not c["gold"] and c["ids"]]
    return float(np.quantile(tops, 0.96))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repos", nargs="+")
    ap.add_argument("--out", default="eval/results.json")
    a = ap.parse_args()
    start = time.time()
    with tempfile.TemporaryDirectory() as work:
        data = {Path(r).resolve().name: prepare(r, Path(work)) for r in a.repos}

    # Only repositories with enough later attempts can be scored on their own.
    testable = [n for n, cs in data.items() if sum(bool(c["gold"]) for c in cs) >= 20]
    report = {"repositories": list(data), "held_out": {}, "examples": {
        n: sum(bool(c["gold"]) for c in cs) for n, cs in data.items()}}
    for name in testable:
        train = {n: cs for n, cs in data.items() if n != name}
        pos = [c for c in data[name] if c["gold"]]
        hard = [c for c in pos if not c["easy"]]
        entry = {"ranking": {}, "ranking_different_title": {}, "warning": {}}
        for mode in ("bm25", "hybrid", "full"):
            label = {"bm25": "bm25", "hybrid": "bm25+lsa", "full": "bm25+lsa+files"}[mode]
            entry["ranking"][label] = rank_metrics([c["baseline"][mode] for c in pos], pos)
            entry["ranking_different_title"][label] = rank_metrics([c["baseline"][mode] for c in hard], hard)
        for kind in MODELS:
            model = fit(kind, [c for cs in train.values() for c in cs])
            entry["ranking"][kind] = rank_metrics([rerank(model, c)[0] for c in pos], pos)
            entry["ranking_different_title"][kind] = rank_metrics([rerank(model, c)[0] for c in hard], hard)
            t = choose_threshold(kind, train)
            caught, npos, false, nneg = gate(model, data[name], t)
            entry["warning"][kind] = {"threshold": round(t, 3), "caught": round(caught / npos, 3),
                                      "false_warnings": round(false / nneg, 3)}
        # Is the model's gain over the best untrained ranking more than noise?
        model = fit("logistic", [c for cs in train.values() for c in cs])
        diff = np.array([
            bool(set(rerank(model, c)[0][:3]) & c["gold"]) - bool(set(c["baseline"]["full"][:3]) & c["gold"])
            for c in pos], dtype=float)
        boot = np.random.default_rng(0).choice(diff, (10000, len(diff))).mean(axis=1)
        entry["recall@3_gain"] = {"value": round(float(diff.mean()), 3),
                                  "ci95": [round(float(q), 3) for q in np.quantile(boot, [0.025, 0.975])]}
        report["held_out"][name] = entry
        print(name, json.dumps(entry))

    # Ship the logistic model: it did best on the largest held-out repository and
    # its weights are readable. This choice used held-out results (see EVALUATION.md).
    model = fit("logistic", [c for cs in data.values() for c in cs])
    threshold = choose_threshold("logistic", data)
    scaler, lr = model[0], model[1]
    MODEL_PATH.parent.mkdir(exist_ok=True)
    MODEL_PATH.write_text(json.dumps({
        "features": features.NAMES, "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "coef": lr.coef_[0].tolist(), "intercept": float(lr.intercept_[0]), "threshold": threshold}, indent=1))
    report["weights"] = dict(zip(features.NAMES, np.round(lr.coef_[0], 2).tolist()))
    report.update(shipped="logistic", shipped_threshold=round(threshold, 3), seconds=round(time.time() - start))
    Path(a.out).write_text(json.dumps(report, indent=2))
    print("shipped logistic", round(threshold, 3), report["seconds"], "s")


if __name__ == "__main__":
    main()
