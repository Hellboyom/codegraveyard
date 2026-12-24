"""Is the old failure still relevant to today's code?"""
from __future__ import annotations

import re
import subprocess
from functools import lru_cache

from .gitlog import SHA_RE, Commit, added_lines, git

TICKET_RE = re.compile(r"#(\d{2,7})\b")

STATUS_TEXT = {
    "restored": "The reverted code is back in the codebase today.",
    "revisited": "Someone came back to this later. Read the follow-up first.",
    "moved": "The files involved have mostly gone, so the reason may no longer apply.",
    "standing": "No later attempt found. Treat the original objection as open.",
}


def follow_ups(commits: list[Commit], pairs: list[tuple[Commit, Commit]]) -> dict[str, list[Commit]]:
    """Later commits that cite either half of a revert pair."""
    owner: dict[str, str] = {}
    since: dict[str, str] = {}
    for original, revert in pairs:
        owner[original.sha[:7]] = owner[revert.sha[:7]] = original.sha
        since[original.sha] = revert.date
    full = {s[:7]: s for o, r in pairs for s in (o.sha, r.sha)}
    out: dict[str, list[Commit]] = {}
    for c in commits:
        if c.is_revert:
            continue
        for token in SHA_RE.findall(c.body):
            key = token[:7]
            if key in owner and full[key].startswith(token) and c.date > since[owner[key]]:
                bucket = out.setdefault(owner[key], [])
                if c not in bucket:
                    bucket.append(c)
    return out


class Workspace:
    """Cheap, cached questions about the current checkout."""

    def __init__(self, repo: str):
        self.repo = repo
        self.tracked = set(git(repo, "ls-files").splitlines())

    @lru_cache(maxsize=2048)
    def lines(self, path: str) -> frozenset[str]:
        if path not in self.tracked:
            return frozenset()
        try:
            text = git(self.repo, "show", f"HEAD:{path}")
        except subprocess.CalledProcessError:  # e.g. a submodule, which has no file content
            return frozenset()
        return frozenset(l.strip() for l in text.splitlines())


def assess(ws: Workspace, original: Commit, diff: str, later: list[Commit]) -> dict:
    added = added_lines(diff)
    total = sum(len(v) for v in added.values())
    present = sum(line in ws.lines(path) for path, ls in added.items() for line in ls)
    alive = sum(f in ws.tracked for f in original.files)
    code_back = present / total if total else 0.0
    files_alive = alive / len(original.files) if original.files else 1.0

    # Docs-only or tiny changes give too little signal to claim the code is back.
    if total >= 3 and code_back >= 0.7:
        status = "restored"
    elif later:
        status = "revisited"
    elif files_alive < 0.5:
        status = "moved"
    else:
        status = "standing"
    return {
        "status": status,
        "summary": STATUS_TEXT[status],
        "code_present": round(code_back, 2),
        "files_alive": round(files_alive, 2),
    }
