# Evaluation

Reproduce: `PYTHONPATH=. python eval/train.py <ten repositories>` (raw output: `eval/results.json`).
Repositories: Django, CPython, Ansible, pandas, scikit-learn, NumPy, pytest, pip, SQLAlchemy, Flask.

## Question

If Code Graveyard had existed, would it have warned the author of a later attempt?

## Labels

A later commit is a positive if it cites a reverted change, or fixes the same ticket as one.
These are proxies; nobody hand-checked them. 389 positives in total, 329 from CPython.
Hashes, issue references, links and sentences mentioning reverting or re-applying are removed
from queries. Only changes reverted before the query date are searchable. The dense retriever
is fitted without the query commits. 300 ordinary commits per repository are negatives.

## Protocol

Leave one repository out: the ranker and the threshold are learned from the other nine, then
tested on the one left out. Only Django and CPython have enough positives (20+) to report.
The threshold is the 96th percentile of top scores on ordinary commits, obtained out of fold.

## Results (held out)

| | CPython R@1 | R@3 | MRR | Django R@1 | R@3 | MRR |
|---|---|---|---|---|---|---|
| BM25 | 59.0 | 65.3 | .639 | 85.7 | 88.6 | .888 |
| BM25 + LSA | 55.3 | 66.0 | .622 | 85.7 | 91.4 | .891 |
| + file overlap | 57.4 | 67.5 | .643 | 85.7 | 91.4 | .893 |
| Logistic ranker | 61.1 | 70.2 | .668 | 85.7 | 91.4 | .898 |
| Boosted trees | 56.8 | 65.7 | .635 | 85.7 | 94.3 | .909 |

## Reading this honestly

- The learned ranker's CPython gain (+2.7 points at top 3, 95% bootstrap interval 0.0 to 5.5) is borderline.
- Django's 35 cases cannot separate the methods.
- Logistic regression was chosen after seeing these held-out numbers, so they are slightly optimistic for it.
- The CPython threshold was learned from repositories with few positives and catches only 34.7%.
- Same-ticket commits often reuse wording, which likely makes this easier than human-written queries.
- The bootstrap treats cases as independent; related commits make the real interval wider.

## Next experiments

1. Hand-label 100 queries written by people.
2. Add neural embeddings and a cross-encoder as ranker features, and measure the gain.
3. Collect more positives from repositories that record reverts consistently.
