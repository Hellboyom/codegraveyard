"""Optional source: closed-but-unmerged pull requests and their discussion."""
from __future__ import annotations

import json
import urllib.request
from typing import Callable

API = "https://api.github.com"


def http_get(url: str, token: str | None) -> object:
    headers = {"accept": "application/vnd.github+json", "user-agent": "code-graveyard"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as res:
        return json.load(res)


def rejected_pulls(repo: str, token: str | None = None, limit: int = 100,
                   get: Callable = http_get) -> list[dict]:
    """PRs closed without merging, shaped like revert records.

    Note: some projects (Django among them) land PRs by rebasing and closing,
    so check the project's merge habit before trusting this source.
    """
    found: list[dict] = []
    page = 1
    while len(found) < limit:
        batch = get(f"{API}/repos/{repo}/pulls?state=closed&per_page=100&page={page}", token)
        if not batch:
            break
        for pr in batch:
            if pr.get("merged_at") or len(found) >= limit:
                continue
            n = pr["number"]
            files = get(f"{API}/repos/{repo}/pulls/{n}/files?per_page=100", token)
            talk = get(f"{API}/repos/{repo}/issues/{n}/comments?per_page=100", token)
            comments = [c["body"] for c in talk
                        if c.get("body") and c.get("user", {}).get("type") != "Bot"]
            found.append({
                "id": f"pr-{n}", "kind": "pull_request", "title": pr["title"],
                "body": pr.get("body") or "", "author": pr["user"]["login"],
                "tried_on": pr["created_at"], "ended_on": pr["closed_at"],
                "reason": "\n\n".join(comments[-3:]),
                "files": [f["filename"] for f in files],
                "diff": "\n".join(f"+++ b/{f['filename']}\n{f.get('patch', '')}" for f in files),
                "url": pr["html_url"],
            })
        page += 1
    return found
