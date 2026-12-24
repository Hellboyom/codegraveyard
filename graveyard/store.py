"""Build the graveyard from a repository and keep it in SQLite."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import joblib

from . import __version__

from .explain import stated_reason
from .gitlog import Commit, diff_of, git, pair_reverts, read_commits
from .verdict import Workspace, assess, follow_ups

DIFF_KEEP = 220


def web_url(repo: str) -> str:
    try:
        url = git(repo, "remote", "get-url", "origin").strip()
    except Exception:
        return ""
    url = url.removesuffix(".git").replace("git@github.com:", "https://github.com/")
    return url if url.startswith("https://") else ""


def brief(c: Commit) -> dict:
    return {"sha": c.sha, "date": c.date, "author": c.author, "title": c.subject}


def build(repo: str, db: str, extra: list[dict] | None = None, progress=print) -> int:
    commits = read_commits(repo)
    pairs = pair_reverts(commits)
    progress(f"{len(commits)} commits, {len(pairs)} reverted changes")
    later = follow_ups(commits, pairs)
    ws, base = Workspace(repo), web_url(repo)
    records = []
    for original, revert in pairs:
        diff = diff_of(repo, original.sha)
        records.append({
            "id": original.sha[:12], "kind": "revert", "title": original.subject,
            "body": original.body, "author": original.author,
            "tried_on": original.date, "ended_on": revert.date,
            "reason": stated_reason(revert.body), "files": list(original.files),
            "diff": "\n".join(diff.splitlines()[:DIFF_KEEP]),
            "url": f"{base}/commit/{original.sha}" if base else "",
            "undone_by": {**brief(revert), "url": f"{base}/commit/{revert.sha}" if base else ""},
            "follow_ups": [brief(c) for c in later.get(original.sha, [])[:5]],
            "today": assess(ws, original, diff, later.get(original.sha, [])),
        })
    for item in extra or []:
        item.setdefault("follow_ups", [])
        item.setdefault("undone_by", None)
        item.setdefault("today", {"status": "standing", "summary": "Closed without merging.",
                                  "code_present": 0.0, "files_alive": 1.0})
        records.append(item)

    Path(db).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db) as con:
        con.executescript("""
            DROP TABLE IF EXISTS graves; DROP TABLE IF EXISTS messages; DROP TABLE IF EXISTS meta;
            CREATE TABLE graves (id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE messages (text TEXT NOT NULL);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);""")
        con.executemany("INSERT OR REPLACE INTO graves VALUES (?, ?)",
                        [(r["id"], json.dumps(r)) for r in records])
        con.executemany("INSERT INTO messages VALUES (?)", [(c.message,) for c in commits])
        name = base.rsplit("/", 2)[-2:] if base else [Path(repo).resolve().name]
        con.executemany("INSERT INTO meta VALUES (?, ?)",
                        [("repo", "/".join(name)), ("commits", str(len(commits)))])
    return len(records)


def doc_text(r: dict) -> str:
    changed = "\n".join(l[1:] for l in r["diff"].splitlines()
                        if l[:1] in "+-" and l[:3] not in ("+++", "---"))
    # The title is repeated so it outweighs incidental words from the diff.
    return f"{r['title']}\n{r['title']}\n{r['body']}\n{r['reason']}\n{' '.join(r['files'])}\n{changed[:3000]}"


def load_records(db: str) -> tuple[list[dict], list[str], dict]:
    if not Path(db).exists():
        raise FileNotFoundError(f"No index at {db}. Run: graveyard index <repo>")
    with sqlite3.connect(db) as con:
        graves = [json.loads(d) for (d,) in con.execute("SELECT data FROM graves")]
        background = [t for (t,) in con.execute("SELECT text FROM messages")]
        meta = dict(con.execute("SELECT key, value FROM meta"))
    graves.sort(key=lambda r: r["ended_on"], reverse=True)
    return graves, background, meta


class Graveyard:
    """A loaded, searchable index for one repository."""

    def __init__(self, db: str):
        from .ranker import Ranker
        from .retrieval import HybridIndex
        self.ranker = Ranker.load()
        cache = Path(db).with_suffix(".index")
        embeddings = os.getenv("GRAVEYARD_EMBEDDINGS", "")
        stamp = (Path(db).stat().st_mtime_ns if Path(db).exists() else 0, embeddings, __version__)
        graves, background, meta = load_records(db)
        if not graves:
            raise ValueError("This history has no reverted or rejected changes to search.")
        self.graves, self.meta = graves, meta
        self.by_id = {r["id"]: r for r in graves}
        # Fitting the index is the slow part, so keep it next to the database.
        # The cache is a pickle written by this program; do not share data folders.
        if cache.exists() and not embeddings:
            saved_stamp, index = joblib.load(cache)
            if saved_stamp == stamp:
                self.index = index
                return
        self.index = HybridIndex([doc_text(r) for r in graves], [r["files"] for r in graves],
                                 background[-40000:], [r["title"] for r in graves])
        if not embeddings:
            joblib.dump((stamp, self.index), cache)

    def check(self, description: str, files: list[str] | None = None, limit: int = 5) -> dict:
        hits = self.ranker.search(self.index, description, files)[:limit]
        results = [{**self.graves[i], "confidence": c, "signals": s, "why": why,
                    "strong": c >= self.ranker.threshold} for i, c, s, why in hits]
        return {"warning": any(r["strong"] for r in results), "results": results}
