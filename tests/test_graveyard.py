import subprocess

import pytest

from graveyard.cli import report
from graveyard.explain import stated_reason
from graveyard.github import rejected_pulls
from graveyard.gitlog import pair_reverts, read_commits
from graveyard.retrieval import path_overlap, tokenize
from graveyard.store import Graveyard, build


def sh(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo, path, text, message):
    (repo / path).write_text(text)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-qm", message)
    return sh(repo, "rev-parse", "HEAD")


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "shop"
    r.mkdir()
    sh(r, "init", "-q")
    sh(r, "config", "user.email", "t@example.com")
    sh(r, "config", "user.name", "Tester")
    commit(r, "cart.py", "def total(items):\n    return sum(items)\n", "Add cart totals")
    commit(r, "README.md", "shop\n", "Write readme")
    commit(r, "mail.py", "def send(to):\n    return to\n", "Add mail helper")
    bad = commit(r, "cart.py",
                 "CACHE = {}\ndef total(items):\n    key = tuple(items)\n"
                 "    cached_value = CACHE.get(key)\n    CACHE[key] = cached_value or sum(items)\n"
                 "    return CACHE[key]\n", "Cache cart totals in memory")
    sh(r, "revert", "--no-commit", bad)
    sh(r, "commit", "-qm",
       f'Revert "Cache cart totals in memory"\n\nThis reverts commit {bad}.\n\n'
       "The cache grew without limit and workers ran out of memory.")
    return r


def test_pairs_revert_with_original(repo):
    [(original, revert)] = pair_reverts(read_commits(str(repo)))
    assert original.subject == "Cache cart totals in memory"
    assert revert.is_revert


def test_reason_drops_boilerplate():
    body = "This reverts commit abc1234.\n\nIt broke logins on Safari.\n\nThanks Sam for the report."
    assert stated_reason(body) == "It broke logins on Safari."
    assert stated_reason("This reverts commit abc1234.") == ""


def test_identifiers_are_split():
    assert {"get_cached_total", "cached", "total"} <= set(tokenize("get_cached_total"))
    assert {"http", "response"} <= set(tokenize("HTTPResponse"))


def test_path_overlap():
    assert path_overlap(["a/x.py"], ["a/x.py"]) == 1.0
    assert 0 < path_overlap(["b/x.py"], ["a/x.py"]) < 1
    assert path_overlap([], ["a/x.py"]) == 0


def test_end_to_end_warns_and_abstains(repo, tmp_path):
    db = str(tmp_path / "g.db")
    assert build(str(repo), db, progress=lambda _: None) == 1
    yard = Graveyard(db)
    found = yard.check("cache the cart totals in memory", ["cart.py"])
    assert found["warning"]
    assert found["results"][0]["today"]["status"] == "standing"
    assert "ran out of memory" in report(found)
    assert not yard.check("redesign the onboarding illustration")["warning"]


def test_github_source_skips_merged_pulls():
    def fake(url, token):
        if "&page=1" in url and "/pulls?" in url:
            base = {"user": {"login": "a"}, "created_at": "2025-01-01", "closed_at": "2025-01-02",
                    "html_url": "https://github.com/o/r/pull/1", "body": None}
            return [{**base, "number": 1, "title": "Rejected", "merged_at": None},
                    {**base, "number": 2, "title": "Merged", "merged_at": "2025-01-02"}]
        if url.endswith("files?per_page=100"):
            return [{"filename": "a.py", "patch": "+x = 1"}]
        if "/comments" in url:
            return [{"body": "Too risky.", "user": {"type": "User"}}]
        return []

    [only] = rejected_pulls("o/r", get=fake)
    assert (only["title"], only["reason"], only["files"]) == ("Rejected", "Too risky.", ["a.py"])


def test_api(repo, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from graveyard import api

    db = str(tmp_path / "g.db")
    build(str(repo), db, progress=lambda _: None)
    monkeypatch.setenv("GRAVEYARD_DB", db)
    api.load.cache_clear()
    client = TestClient(api.app)
    assert client.get("/api/overview").json()["graves"] == 1
    assert client.post("/api/check", json={"description": "cache cart totals"}).json()["results"]
    assert client.post("/api/check", json={}).status_code == 422
    assert client.get("/api/graves/nope").status_code == 404


def test_model_is_optional_and_may_decline(monkeypatch):
    from graveyard import explain

    for name in ("ANTHROPIC_API_KEY", "OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert explain.summarise("anything") is None
    monkeypatch.setenv("OLLAMA_MODEL", "local")
    monkeypatch.setattr(explain, "_post", lambda *a: {"response": "NO_REASON"})
    assert explain.summarise("x") is None
    monkeypatch.setattr(explain, "_post", lambda *a: {"response": "Benchmark first."})
    assert explain.summarise("x") == "Benchmark first."


def test_control_characters_in_messages_do_not_break_parsing(repo):
    commit(repo, "a.txt", "x", "Odd message\n\nHas \x1e and \x1d and \x1f inside.")
    assert read_commits(str(repo))[-1].files == ("a.txt",)


def test_model_scores_are_probabilities_with_reasons(repo, tmp_path):
    db = str(tmp_path / "g.db")
    build(str(repo), db, progress=lambda _: None)
    first = Graveyard(db).check("cache cart totals", ["cart.py"])["results"][0]
    assert 0 <= first["confidence"] <= 1 and len(first["why"]) == 4
    # The second load comes from the cached index and must agree.
    assert Graveyard(db).check("cache cart totals", ["cart.py"])["results"][0]["confidence"] == first["confidence"]


def test_api_serves_several_repositories_and_rejects_paths(repo, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from graveyard import api

    for name in ("one", "two"):
        build(str(repo), str(tmp_path / "data" / f"{name}.db"), progress=lambda _: None)
    monkeypatch.delenv("GRAVEYARD_DB", raising=False)
    monkeypatch.setenv("GRAVEYARD_DATA", str(tmp_path / "data"))
    client = TestClient(api.app)
    assert client.get("/api/overview?repo=two").json()["repositories"] == ["one", "two"]
    assert client.get("/api/overview?repo=../two").status_code == 404
