"""Mine labelled examples from history: later attempts and the revert they repeat."""
from __future__ import annotations

import random
import re

from .gitlog import SHA_RE, Commit, pair_reverts
from .verdict import follow_ups

TICKET = re.compile(r"(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)[:\s]+(?:#|gh-)(\d+)|\b(?:gh|bpo)-(\d+)", re.I)
GIVEAWAY = re.compile(r"revert|re-?appl|re-?land|follow[- ]?up|regression in|backport|cherry[- ]pick", re.I)
ANY_REF = re.compile(r"(?:#|\b(?:gh|bpo|GH)-)\d+|https?://\S+")


def tickets(text: str) -> set[str]:
    return {a or b for a, b in TICKET.findall(text)}


def scrub(text: str) -> str:
    """Remove anything that would hand the answer to the retriever."""
    keep = [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if not GIVEAWAY.search(s)]
    return ANY_REF.sub("", SHA_RE.sub("", "\n".join(keep))).strip()


def positives(commits: list[Commit]) -> list[tuple[Commit, set[str]]]:
    pairs = pair_reverts(commits)
    found: dict[str, tuple[Commit, set[str]]] = {}
    for original_sha, later in follow_ups(commits, pairs).items():
        for c in later:
            found.setdefault(c.sha, (c, set()))[1].add(original_sha[:12])
    by_ticket: dict[str, list] = {}
    for original, revert in pairs:
        for t in tickets(original.message):
            by_ticket.setdefault(t, []).append((original.sha, revert))
    for c in commits:
        if c.is_revert:
            continue
        gold = {sha[:12] for t in tickets(c.message) for sha, revert in by_ticket.get(t, [])
                if c.date > revert.date and c.sha != sha}
        if gold:
            found.setdefault(c.sha, (c, set()))[1].update(gold)
    # A query must still say something once the giveaways are gone.
    return sorted((p for p in found.values() if len(scrub(p[0].message)) >= 20), key=lambda p: p[0].date)


def negatives(commits: list[Commit], after: str, exclude: set[str], n: int, seed: int = 7) -> list[Commit]:
    pool = [c for c in commits if c.date > after and c.files and not c.is_revert
            and c.sha not in exclude and len(scrub(c.message)) >= 20]
    return random.Random(seed).sample(pool, min(n, len(pool)))
