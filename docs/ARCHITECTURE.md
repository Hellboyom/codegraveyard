# Architecture

```
git history ──> gitlog.pair_reverts ──┐
GitHub closed PRs (optional) ─────────┼─> store.build ──> SQLite
current checkout ──> verdict.assess ──┘
                                              │
 query (text, files, diff) ──> HybridIndex (50 candidates) ──> Ranker ──> threshold ──> API / CLI / PR bot
```

| Module | Responsibility |
|---|---|
| `gitlog.py` | Parse history; pair reverts by hash, falling back to the quoted title |
| `github.py` | Optional: closed, unmerged pull requests |
| `store.py` | Build records, persist them, load a searchable index |
| `retrieval.py` | Tokeniser, BM25, LSA or neural embeddings, fusion |
| `features.py`, `ranker.py` | 13 features per candidate; logistic regression loaded from JSON |
| `dataset.py`, `eval/train.py` | Mine labelled examples; train and test by repository |
| `verdict.py` | Follow-up detection and relevance to today's code |
| `explain.py` | Extract the stated reason; optional model summary |
| `api.py`, `web/` | FastAPI and a dependency-free front end |

## Design decisions

**One record per reverted change, not per text chunk.** The unit a developer cares about is
an attempt and its outcome. Splitting it would separate the reason from the code it describes.

**Identifier-aware tokens.** `parse_header_parameters` is indexed whole and as `parse`,
`header`, `parameters`, so both exact names and plain English match.

**Two stages.** Sparse BM25, LSA and path overlap are cheap and pick 50 candidates. The trained
ranker only scores those, so query time stays in milliseconds.

**Logistic regression, not a bigger model.** With under 400 positive queries, boosted trees did
worse on the largest held-out project. Linear weights also let the UI show why something matched.

**JSON weights, not a pickle.** Loading the shipped model executes no code. The per-repository
`.index` cache is a pickle written by the program itself, so do not share data folders.

**Relative features.** Scores are compared with the best rival in the same query, which transfers
between repositories better than raw BM25 values.

**The language model is not in the critical path.** Retrieval, ranking, verdicts and quotes are deterministic.
A summary is optional, labelled as generated, shown next to the original quote, and may
decline. Commit text is passed as data with an instruction to ignore instructions inside it,
which lowers but does not remove prompt-injection risk. The model has no tools.

**Repository text is never rendered as HTML.** The front end builds DOM nodes with text only.

## Verdicts

| Status | Rule, checked in this order |
|---|---|
| Code is back | at least 3 meaningful added lines, 70% or more present in the same files today |
| Tried again | a later commit cites the original or the revert |
| Code has moved | fewer than half of the touched files still exist |
| Still reverted | none of the above |

## Scaling

One SQLite file and cached index per repository; up to 12 stay loaded. Search is in memory.
The next steps would be incremental indexing (store the last processed commit) and a vector
database if a single repository reached hundreds of thousands of records.

## Deployment

`docker build -t code-graveyard . && docker run -p 8000:8000 code-graveyard`

The app has no authentication or rate limiting. It suits a public demo over public history.
Add both before indexing private code or configuring a paid model.
