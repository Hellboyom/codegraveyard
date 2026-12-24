"""Read Git history and pair every revert with the commit it undid."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

# Long markers: single control characters do turn up inside real commit messages.
RS, FS, END = "\x1e\x1egy-commit\x1e", "\x1f\x1fgy\x1f", "\x1d\x1dgy-files\x1d"
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
REVERTS_RE = re.compile(r"[Tt]his (?:partially )?reverts(?: commits?)? ([0-9a-f]{7,40})")
QUOTED_RE = re.compile(r'^(?:\[[^\]]+\]\s*)?Revert(?:ed)?\s+"(.+?)"?\.?$')


@dataclass(frozen=True)
class Commit:
    sha: str
    date: str
    author: str
    subject: str
    body: str
    files: tuple[str, ...]

    @property
    def message(self) -> str:
        return f"{self.subject}\n\n{self.body}".strip()

    @property
    def is_revert(self) -> bool:
        return self.subject.lower().startswith("revert") or bool(REVERTS_RE.search(self.body))


def git(repo: str, *args: str) -> str:
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True)
    return out.stdout.decode("utf-8", errors="replace")


def read_commits(repo: str) -> list[Commit]:
    """All commits, oldest first."""
    esc = lambda m: "".join(f"%x{ord(ch):02x}" for ch in m)
    fmt = f"{esc(RS)}%H{esc(FS)}%aI{esc(FS)}%an{esc(FS)}%s{esc(FS)}%b{esc(END)}"
    raw = git(repo, "-c", "core.quotepath=off", "log", "--reverse", "--date-order",
              "--name-only", f"--format={fmt}")
    commits = []
    for chunk in raw.split(RS)[1:]:
        head, _, names = chunk.partition(END)
        sha, date, author, subject, body = head.split(FS, 4)
        files = tuple(n for n in names.strip().splitlines() if n)
        commits.append(Commit(sha, date, author, subject, body.strip(), files))
    return commits


class ShaIndex:
    """Resolve abbreviated hashes against the history."""

    def __init__(self, commits: list[Commit]):
        self._short: dict[str, list[Commit]] = {}
        for c in commits:
            self._short.setdefault(c.sha[:7], []).append(c)

    def find(self, prefix: str) -> Commit | None:
        hits = [c for c in self._short.get(prefix[:7], []) if c.sha.startswith(prefix)]
        return hits[0] if len(hits) == 1 else None


def pair_reverts(commits: list[Commit]) -> list[tuple[Commit, Commit]]:
    """Return (original, revert) pairs.

    A hash named in the message is trusted first. Otherwise the quoted title in
    'Revert "..."' is matched against the latest earlier commit with that subject.
    """
    by_sha = ShaIndex(commits)
    by_subject: dict[str, Commit] = {}
    pairs: dict[str, tuple[Commit, Commit]] = {}
    for c in commits:
        if c.is_revert:
            targets = [t for t in map(by_sha.find, REVERTS_RE.findall(c.body)) if t]
            if not targets and (m := QUOTED_RE.match(c.subject)):
                wanted = m.group(1).rstrip(".")
                if wanted in by_subject:
                    targets = [by_subject[wanted]]
            for t in targets:
                # A revert of a revert is a re-application, not a new failure.
                if not t.is_revert and t.date <= c.date:
                    pairs[t.sha] = (t, c)
        by_subject[c.subject.rstrip(".")] = c
    return list(pairs.values())


def diff_of(repo: str, sha: str, max_lines: int = 4000) -> str:
    text = git(repo, "show", "--format=", "--unified=3", "--no-color", sha)
    return "\n".join(text.splitlines()[:max_lines])


def added_lines(diff: str) -> dict[str, list[str]]:
    """Meaningful added lines per file, used to check whether code came back."""
    out: dict[str, list[str]] = {}
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif path and line.startswith("+") and len(line[1:].strip()) >= 16:
            out.setdefault(path, []).append(line[1:].strip())
    return out


def files_in_diff(text: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"^\+\+\+ b/(\S+)", text, re.M)))
