# Evaluation on documents people wrote

The generated benchmark (`python -m provenance eval`) builds its documents from sentence templates, and the rule-based extractor was written around the same templates. Its near-perfect scores show that the pipeline works on the patterns it was built for. They do not show that it works on documents people write. The sets in this folder are the counterweight. Every run reports them, and their numbers are the ones to quote when someone asks how well Provenance works.

```bash
python -m provenance eval-docs evaluation/handwritten-v1 --markdown reports/handwritten-v1.md
```

## The sets

| Set | Documents | Use |
| --- | --- | --- |
| [`gitlab-handbook-dev`](gitlab-handbook-dev/README.md) | 10 real pages from GitLab's public handbook, 11 conflicts | Development: improve extraction against it |
| `handwritten-v1` | 14 written for a fictional company, 18 conflicts | Held out: run once after a change, never tune against it |

## handwritten-v1

The set has 14 documents from a fictional company: policies, a handbook, an FAQ, runbooks, a price list, a sales playbook, a support handbook, an SLA and an architecture page. They contain 18 labelled conflicts and 13 labelled look-alikes that are not conflicts: different scopes, the same value written differently, historical values, and a reminder date next to a deadline.

**How it was made.** The documents were written in the plain, varied language of real company documents. They use tables, FAQ answers, numbered steps, numbers written as words, negations ("we no longer force password changes") and conditions. They were not written to fit or to avoid the extractor's patterns. The labels were written at the same time as the documents, before the first run, and have not been changed since. One look-alike was dropped before the first run because its label was arguable.

**Limits, stated plainly.**
- The documents are realistic but invented. They were written by the same AI assistant that worked on this code, and it knew how the extractor works. A real company's documents are messier: scanned PDFs, tables split across pages, and acronyms nobody defines.
- One person labelled them, with no second labeller and no agreement figure. The labelling guidelines in `docs/labelling-guidelines.md` call for double labelling, and this set does not meet that bar.
- 18 conflicts is a small sample. One more or one fewer hit moves recall by about 6 points.

**Do not tune against this set.** It is useful only while nothing has been fitted to it. To improve extraction, write or collect a separate development set, improve the code against that, and then run v1 once to see whether the change carries over. If v1 is ever used for tuning, freeze a v2 and report both.

## Adding real documents

The most valuable next step is a set made of real documents.

1. Collect 30 to 50 documents from one organisation, with permission. Prefer a mix of policies, runbooks, FAQs and wiki pages that overlap in topic.
2. Put them in `<set>/docs/` and give each one owners, either in front matter or in a `docs/.provenance.yaml` with `owner_team` and `owner_ids`.
3. Two people independently list every pair of statements that a reader would want flagged, and every pair that looks like a conflict but is not. Each pair goes in `labels.yaml` as two exact quotes. Settle disagreements and record the agreement rate.
4. Freeze the set. Run `eval-docs`, publish the report including the misses and false positives, and add the set to CI.

The format is in the docstring of `provenance/benchmark/external.py`.
