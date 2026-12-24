"""Turn a (query, past attempt) pair into numbers a model can learn from."""
from __future__ import annotations

import os

import numpy as np

from .retrieval import HybridIndex

NAMES = ["bm25_relative", "word_coverage", "similarity", "similarity_relative", "path_overlap",
         "name_overlap", "folder_overlap", "title_in_query", "query_in_doc", "rank_prior",
         "bm25_margin", "attempt_breadth", "query_length"]


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def build(index: HybridIndex, order: list[int], s: dict) -> np.ndarray:
    """One row per candidate. Relative features compare a candidate with its rivals."""
    if not order:
        return np.zeros((0, len(NAMES)))
    q, paths = s["query"], s["paths"]
    lex = s["lex"][order]
    sem = np.maximum(s["sem"][order], 0)
    top_lex, top_sem = max(lex.max(), 1e-9), max(sem.max(), 1e-9)
    ranked = np.sort(lex)[::-1]
    second = ranked[1] if len(ranked) > 1 else 0.0
    names = {os.path.basename(p) for p in paths}
    folders = {os.path.dirname(p) for p in paths}
    rows = []
    for rank, i in enumerate(order):
        files = index.files[i]
        title = index.titles[i]
        rows.append([
            lex[rank] / top_lex,
            s["coverage"][i],
            sem[rank],
            sem[rank] / top_sem,
            min(s["overlap"][i], 1.0),
            _jaccard(names, {os.path.basename(p) for p in files}),
            _jaccard(folders, {os.path.dirname(p) for p in files}),
            len(title & q) / len(title) if title else 0.0,
            len(q & index.terms[i]) / len(q) if q else 0.0,
            1.0 / (1 + rank),
            (lex[rank] - (second if lex[rank] >= ranked[0] else ranked[0])) / top_lex,
            np.log1p(len(files)),
            np.log1p(len(q)),
        ])
    return np.array(rows)
