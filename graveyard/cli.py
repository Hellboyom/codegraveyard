"""Command line: index, check, serve."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .gitlog import files_in_diff
from .store import Graveyard, build

def resolve_db(explicit: str | None, repo: str | None = None) -> str:
    """--db wins, then GRAVEYARD_DB, then data/<repository>.db."""
    if explicit or os.getenv("GRAVEYARD_DB"):
        return explicit or os.environ["GRAVEYARD_DB"]
    data = Path(os.getenv("GRAVEYARD_DATA", "data"))
    if repo:
        return str(data / f"{Path(repo).resolve().name}.db")
    found = sorted(data.glob("*.db"))
    if len(found) > 1:
        sys.exit("Several repositories are indexed. Pick one with --db " + " | ".join(map(str, found)))
    return str(found[0] if found else data / "graveyard.db")


def report(found: dict) -> str:
    """Markdown used by the CLI and the pull request bot."""
    strong = [r for r in found["results"] if r["strong"]][:3]
    if not strong:
        return "No earlier attempt matched closely enough to warn about."
    lines = ["### This looks like something that was rolled back before", ""]
    for r in strong:
        link = f"[{r['id']}]({r['url']})" if r["url"] else f"`{r['id']}`"
        lines += [f"**{r['title']}** ({link}, ended {r['ended_on'][:10]})",
                  f"> {r['reason'][:400].strip() or 'No reason was written down.'}".replace("\n\n", "\n>\n> "),
                  "", f"Today: {r['today']['summary']}", ""]
    lines.append("_Matches are suggestions. Read the linked history before acting._")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="graveyard", description=__doc__)
    p.add_argument("--db")
    sub = p.add_subparsers(dest="command", required=True)
    ix = sub.add_parser("index", help="read a repository's history")
    ix.add_argument("repo", nargs="+", help="one or more local clones")
    ix.add_argument("--github", metavar="OWNER/NAME", help="also pull rejected PRs")
    ck = sub.add_parser("check", help="check a planned change")
    ck.add_argument("description", nargs="?", default="")
    ck.add_argument("--files", nargs="*", default=[])
    ck.add_argument("--diff", type=argparse.FileType("r"), help="diff file, or - for stdin")
    ck.add_argument("--json", action="store_true")
    sv = sub.add_parser("serve", help="start the web app")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--host", default="127.0.0.1")
    a = p.parse_args(argv)

    if a.command == "index":
        if len(a.repo) > 1 and (a.db or a.github):
            sys.exit("--db and --github apply to one repository at a time.")
        for repo in a.repo:
            extra = None
            if a.github:
                from .github import rejected_pulls
                extra = rejected_pulls(a.github, os.getenv("GITHUB_TOKEN"))
            db = resolve_db(a.db, repo)
            print(f"Indexed {build(repo, db, extra)} records into {db}")
    elif a.command == "check":
        files, text = list(a.files), a.description
        if a.diff:
            diff = a.diff.read()
            files += files_in_diff(diff)
            text += "\n" + "\n".join(l[1:] for l in diff.splitlines()
                                     if l.startswith("+") and not l.startswith("+++"))[:3000]
        if not text.strip() and not files:
            sys.exit("Describe the change, or pass --files or --diff.")
        found = Graveyard(resolve_db(a.db)).check(text, files)
        print(json.dumps(found, indent=2) if a.json else report(found))
    else:
        import uvicorn
        if a.db:
            os.environ["GRAVEYARD_DB"] = a.db
        uvicorn.run("graveyard.api:app", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
