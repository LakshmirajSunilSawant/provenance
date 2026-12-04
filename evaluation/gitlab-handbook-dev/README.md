# GitLab handbook development set

Real company documents: ten pages from GitLab's public handbook, about finance, expenses, rewards, learning, security and time off. GitLab publishes its handbook under CC BY-SA 4.0. Each document's front matter names the page and commit it came from (repository `gitlab-com/content-sites/handbook`, current pages at commit `44a5a9c`, fetched 2026-12-04). The page text is unchanged. Only the front matter was replaced, to add owners and an effective date.

```bash
python -m provenance eval-docs evaluation/gitlab-handbook-dev --markdown reports/gitlab-handbook-dev.md
```

**This is the development set.** Improve extraction and judging against it, then run `handwritten-v1` once to see whether the change carries over. Do not tune against `handwritten-v1`.

## What is in it

- `expenses` (current) and `expenses-2023` (the same page as of 2023-06-19, commit `e0e5248a47`). GitLab changed many limits in between. With both present, the old page plays the role of a stale copy that is still published, which is the decay case Provenance exists for. Ten labelled conflicts come from this pair.
- `incentives` (current) and `incentives-2022` (as of 2022-08-02, commit `7e95a18e5e`).
- `corporate-credit-cards`, `spending-company-money`, `growth-and-development`, `benefits-overview`, `password-standard`, `time-off-types` (current). These contain one cross-page conflict between current pages (team meal limits, `g11`) and a number of look-alikes. Some of them are there only as distractors.

The labels list 11 conflicts and 10 look-alikes. The look-alikes cover the same value written differently, the same value in both versions, different units (per day vs per meal) and different scopes.

The pages are messy in the ways real pages are. The 2023 expense policy is an HTML table inside Markdown, the current pages use Hugo shortcodes (`{{% panel %}}`), and several limits appear only as bullet fragments such as `- $80 limit per person per meal.` whose subject is the heading above them.

## How the conflicts were found

By hand. Pages were searched for amounts and periods, candidate pairs were read in context, and the old and new expense tables were compared row by row. The labels were written before the first run of Provenance on this set.

## Limits, stated plainly

- One labeller (the AI assistant that also wrote the code), with no second labeller and no agreement figure.
- Ten of the eleven conflicts come from a single page and its own history, so they are not independent, and they over-represent one kind of document (an expense policy).
- Pairing an old version with the current one is a simulation of a stale copy. GitLab itself publishes only the current page.
- A search by hand is not exhaustive. There are certainly unlabelled conflicts in these pages, so some detections scored as false positives may be real conflicts. The report lists each false positive with its text, so it can be checked.

## First result (rule-based extractor, offline judge, commit `bfd2402`)

Precision 0.500, recall 0.091 (1 of 11), 2 of 22 labelled statements yield a claim, 0 of 10 look-alikes flagged. The one false positive is a scope difference (the E-Group monthly limit of $20K against the general limit of $5K). The rule extractor misses table cells and bullet fragments whose subject is a heading. This agrees with `handwritten-v1` (recall 0.111).
