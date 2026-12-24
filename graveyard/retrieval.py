"""Hybrid search: BM25, a dense retriever, and file-path overlap."""
from __future__ import annotations

import math
import os
import re
from collections import Counter

import numpy as np
from scipy import sparse
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.preprocessing import normalize

STOP = ENGLISH_STOP_WORDS | {
    "fixed", "fix", "refs", "added", "add", "changed", "change", "thanks", "review",
    "reverted", "revert", "commit", "django", "test", "tests", "py", "use", "used"}
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def tokenize(text: str) -> list[str]:
    """Keep whole identifiers and also their parts: get_FooBar -> get, foo, bar."""
    out = []
    for word in WORD.findall(text):
        low = word.lower()
        parts = [p.lower() for piece in word.split("_") for p in CAMEL.findall(piece)]
        for t in ([low] if len(parts) < 2 else [low, *parts]):
            if len(t) > 1 and t not in STOP:
                out.append(t)
    return out


class BM25:
    """Okapi BM25 over a sparse term matrix, so a query only touches matching columns."""

    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.6):
        n = len(docs)
        self.vocab: dict[str, int] = {}
        rows, cols, vals = [], [], []
        for i, doc in enumerate(docs):
            for term, f in Counter(doc).items():
                rows.append(i)
                cols.append(self.vocab.setdefault(term, len(self.vocab)))
                vals.append(f)
        tf = sparse.csr_matrix((vals, (rows, cols)), shape=(n, max(len(self.vocab), 1)), dtype=float)
        length = np.array([len(d) for d in docs], dtype=float)
        norm = k1 * (1 - b + b * length / max(length.mean() if n else 1.0, 1.0))
        df = np.bincount(tf.indices, minlength=tf.shape[1])
        self.idf = np.log1p((n - df + 0.5) / (df + 0.5))
        self.unseen = math.log(1 + (n + 0.5) / 0.5)
        weighted = tf.tocoo()
        data = self.idf[weighted.col] * weighted.data * (k1 + 1) / (weighted.data + norm[weighted.row])
        self.weights = sparse.csc_matrix((data, (weighted.row, weighted.col)), shape=tf.shape)
        self.presence = (tf > 0).astype(float).tocsc()
        self.n = n

    def _known(self, query: list[str]) -> list[int]:
        return [self.vocab[t] for t in set(query) if t in self.vocab]

    def scores(self, query: list[str]) -> np.ndarray:
        cols = self._known(query)
        return np.asarray(self.weights[:, cols].sum(axis=1)).ravel() if cols else np.zeros(self.n)

    def coverage(self, query: list[str]) -> np.ndarray:
        """Per document, the share of the query's information (by IDF) it contains."""
        cols = self._known(query)
        total = sum(self.idf[c] for c in cols) + self.unseen * (len(set(query)) - len(cols))
        if not cols or not total:
            return np.zeros(self.n)
        return self.presence[:, cols] @ self.idf[cols] / total


class LSA:
    """Offline dense retriever: TF-IDF reduced with SVD. Needs no model download."""

    def __init__(self, background: list[str], docs: list[str], dims: int = 256):
        self.vec = TfidfVectorizer(tokenizer=tokenize, token_pattern=None, lowercase=False,
                                   min_df=2, sublinear_tf=True, max_features=40000)
        x = self.vec.fit_transform(background or docs)
        dims = max(2, min(dims, min(x.shape) - 1))
        self.svd = TruncatedSVD(dims, random_state=0).fit(x)
        self.matrix = self._encode(docs)

    def _encode(self, texts: list[str]) -> np.ndarray:
        return normalize(self.svd.transform(self.vec.transform(texts)))

    def scores(self, query: str) -> np.ndarray:
        return self.matrix @ self._encode([query])[0]


class Transformer:
    """Optional neural embeddings (pip install sentence-transformers)."""

    def __init__(self, docs: list[str], model: str):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model)
        self.matrix = self.model.encode(docs, normalize_embeddings=True)

    def scores(self, query: str) -> np.ndarray:
        return self.matrix @ self.model.encode([query], normalize_embeddings=True)[0]


def path_overlap(a: list[str], b: list[str]) -> float:
    """1.0 for the same files; partial credit for matching file names."""
    if not a or not b:
        return 0.0
    names = {os.path.basename(p) for p in b}
    hit = sum(1.0 if p in b else 0.4 if os.path.basename(p) in names else 0.0 for p in a)
    return hit / math.sqrt(len(a) * len(b))


def rrf(rankings: list[np.ndarray], weights: list[float], k: int = 20) -> np.ndarray:
    """Weighted reciprocal rank fusion. Zero scores earn nothing."""
    fused = np.zeros(len(rankings[0]))
    for scores, w in zip(rankings, weights):
        for rank, i in enumerate(np.argsort(-scores, kind="stable")):
            if scores[i] <= 0:
                break
            fused[i] += w / (k + rank + 1)
    return fused


class HybridIndex:
    """Stage one: fetch candidates cheaply. Stage two lives in ranker.py."""

    def __init__(self, texts: list[str], files: list[list[str]], background: list[str] | None = None,
                 titles: list[str] | None = None):
        self.files = files
        self.titles = [set(tokenize(t)) for t in (titles or [x.split("\n", 1)[0] for x in texts])]
        self.tokens = [tokenize(t) for t in texts]
        self.terms = [set(t) for t in self.tokens]
        self.bm25 = BM25(self.tokens)
        model = os.getenv("GRAVEYARD_EMBEDDINGS")
        self.dense = Transformer(texts, model) if model else LSA(background or texts, texts)

    def candidates(self, query: str, paths: list[str] | None = None, limit: int = 50,
                   mode: str = "full", allowed: np.ndarray | None = None) -> tuple[list[int], dict]:
        """Indices ordered by fused score, plus the raw signals for every document."""
        paths = paths or []
        q = tokenize(query + " " + " ".join(paths))
        lex = self.bm25.scores(q)
        sem = self.dense.scores(query) if mode != "bm25" else np.zeros_like(lex)
        overlap = np.array([path_overlap(paths, f) for f in self.files])
        score = {
            "bm25": lex,
            "dense": sem,
            "hybrid": rrf([lex, sem], [1.0, 0.7]),
            "full": rrf([lex, sem, overlap], [1.0, 0.7, 0.9]),
        }[mode]
        if allowed is not None:
            score = np.where(allowed, score, -np.inf)
        order = [int(i) for i in np.argsort(-score, kind="stable")[:limit] if score[i] > 0]
        signals = {"query": set(q), "lex": lex, "sem": sem, "overlap": overlap,
                   "coverage": self.bm25.coverage(q), "paths": paths, "allowed": allowed}
        return order, signals
