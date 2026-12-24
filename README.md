# Code Graveyard

**Find out whether your change was already tried, shipped and rolled back.**

Git remembers every revert, but nobody reads 35,000 commits before opening a pull request.
Code Graveyard indexes the changes a project has taken back, finds the ones that resemble
what you are about to do, quotes why they were undone, and checks whether that still
applies to today's code.

![Matches for a planned change](docs/results.png)

On Django's history, asking to replace the header parser with the standard library surfaces
a 2025 revert: it had caused a performance regression. It also reports that the code is
**back in the codebase today**, so the story did not end at the revert.

## Quick start

Needs Python 3.10+ and Git.

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

git clone https://github.com/django/django.git ../django
git clone https://github.com/python/cpython.git ../cpython
graveyard index ../django ../cpython                 # one index per repository in data/
graveyard serve                                      # http://127.0.0.1:8000, pick a repository in the header
```

No API key and no model download are required.

## Command line

```bash
graveyard --db data/django.db check "cache permission lookups per request" --files django/contrib/auth/backends.py
git diff main | graveyard --db data/django.db check --diff -
```

## Pull request bot

`.github/workflows/graveyard.yml` comments on a pull request only when a past revert clears
the warning threshold. To use it in another repository, copy the file and replace
`pip install .` with `pip install git+https://github.com/<you>/code-graveyard`.

## How it works

1. **Mine** the history and pair each revert with the commit it undid.
2. **Retrieve** 50 candidates with BM25, a dense retriever (LSA) and file-path overlap.
3. **Re-rank** them with a logistic regression over 13 features, trained on revert history from ten projects.
4. **Warn** only if the model score clears a threshold set from other repositories' false alarms.
5. **Verify** against the current checkout: is the code back, was it retried, do the files still exist?
6. **Explain** by quoting the revert message and listing the signals behind the score. A language model can optionally add a summary.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## Measured results

Each project below was **left out of training** and then tested.

| Recall@3 | CPython (329 cases) | Django (35 cases) |
|---|---|---|
| BM25 | 65.3% | 88.6% |
| BM25 + LSA + files | 67.5% | 91.4% |
| **+ trained ranker** | **70.2%** | **91.4%** |

| Warning gate | CPython | Django |
|---|---|---|
| Later attempts caught | 34.7% | 60.0% |
| False warnings on ordinary commits | 5.0% | 3.0% |

The ranker's gain is small: +2.7 points on CPython (95% interval 0.0 to 5.5) and none on Django at top 3.

### Speed (2-core machine, no GPU)

| | |
|---|---|
| Index six repositories (343,088 commits, 995 reverted changes) | 43 s |
| First load of a repository (fits the index) | 4 to 8 s |
| Later loads (cached) | under 0.25 s |
| Median query | 6 to 13 ms |

Retrain: `PYTHONPATH=. python eval/train.py ../django ../cpython ../ansible ...`

## Limits

- Only explicit reverts (and, optionally, closed pull requests) are seen.
- The warning misses most repeats on CPython. Treat silence as "nothing found", not "safe".
- Training examples are mostly from CPython (329 of 389).
- "Code is back" is a line-matching heuristic.
- The dense retriever is LSA, which is weak on paraphrases.
- The GitHub pull request source and both model providers are tested with stand-ins, not live services.

## Project layout

```
graveyard/   mining, retrieval, verdicts, API, CLI, web UI
eval/        training, held-out evaluation and results
tests/       unit and end-to-end tests
docs/        architecture, evaluation, screenshots
```

MIT licence.
