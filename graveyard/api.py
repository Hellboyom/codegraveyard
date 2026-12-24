"""HTTP API and static web app."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import explain
from .gitlog import files_in_diff
from .store import Graveyard

WEB = Path(__file__).parent / "web"
app = FastAPI(title="Code Graveyard", version="0.1.0")


def repositories() -> dict[str, Path]:
    """Every index in the data folder, or the single file named by GRAVEYARD_DB."""
    if os.getenv("GRAVEYARD_DB"):
        db = Path(os.environ["GRAVEYARD_DB"])
        return {db.stem: db}
    return {p.stem: p for p in sorted(Path(os.getenv("GRAVEYARD_DATA", "data")).glob("*.db"))}


@lru_cache(maxsize=12)
def load(path: str) -> Graveyard:
    return Graveyard(path)


def yard(repo: str | None = None) -> Graveyard:
    found = repositories()
    if not found:
        raise HTTPException(503, "Nothing indexed yet. Run: graveyard index <repo>")
    # Only names that were listed are accepted, so the value is never used as a path.
    path = found.get(repo) if repo else next(iter(found.values()))
    if path is None:
        raise HTTPException(404, "Unknown repository")
    return load(str(path))


class CheckRequest(BaseModel):
    repo: str | None = None
    description: str = Field("", max_length=20_000)
    files: list[str] = Field(default_factory=list, max_length=200)
    diff: str = Field("", max_length=200_000)


def summary(r: dict) -> dict:
    keys = ("id", "kind", "title", "author", "tried_on", "ended_on", "files", "today")
    return {k: r[k] for k in keys}


@app.get("/api/overview")
def overview(repo: str | None = None) -> dict:
    g = yard(repo)
    names = list(repositories())
    return {**g.meta, "key": repo or names[0], "repositories": names, "graves": len(g.graves), "model": explain.provider(),
            "records": [summary(r) for r in g.graves]}


@app.get("/api/graves/{grave_id}")
def grave(grave_id: str, repo: str | None = None) -> dict:
    record = yard(repo).by_id.get(grave_id)
    if record is None:
        raise HTTPException(404, "No such record")
    return record


@app.post("/api/check")
def check(req: CheckRequest) -> dict:
    files = [f.strip() for f in req.files if f.strip()] + files_in_diff(req.diff)
    added = "\n".join(l[1:] for l in req.diff.splitlines()
                      if l.startswith("+") and not l.startswith("+++"))
    text = f"{req.description}\n{added[:3000]}".strip()
    if not text and not files:
        raise HTTPException(422, "Describe the change or paste a diff.")
    return yard(req.repo).check(text, list(dict.fromkeys(files)))


@app.post("/api/graves/{grave_id}/summary")
def summarise(grave_id: str, repo: str | None = None) -> dict:
    r = grave(grave_id, repo)
    if explain.provider() is None:
        raise HTTPException(409, "No language model is configured.")
    evidence = f"TITLE: {r['title']}\nREASON: {r['reason']}\nDIFF:\n{r['diff'][:3000]}"
    try:
        text = explain.summarise(evidence)
    except OSError as exc:
        raise HTTPException(502, "The model did not respond.") from exc
    return {"summary": text}


@app.get("/")
def home() -> FileResponse:
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")
