# Results

Every number here is produced by a command in this repository, and each report records the commit it came from.


## Real pages: GitLab handbook

From `python -m provenance eval-docs evaluation/gitlab-handbook-dev`: 10 pages from GitLab's public handbook (CC BY-SA 4.0), including the 2023 expense policy and the 2022 incentives page next to their current versions, with 11 labelled conflicts and 10 look-alikes. This is the development set: improve extraction against it. The report is in `reports/gitlab-handbook-dev.md`.

| Extractor | Precision | Recall | Conflicts found | False positives | Labelled statements that yield a claim | Look-alikes flagged |
| --- | --- | --- | --- | --- | --- | --- |
| Rules | 0.500 | **0.091** | 1 of 11 | 1 | 2 of 22 | 0 of 10 |

**LLM extraction: not measured yet.** A hybrid run (rules plus `nvidia/nemotron-3.5-super-vl:free` through OpenRouter, sections batched to 10,000 characters) took 27 minutes and ran out of the free tier's 50 requests a day partway through. The sections it did not reach were dropped, so its numbers (the same as rules alone) say nothing about the model. `eval-docs` now prints a warning and lists the failed sections when this happens. On a single section that did complete, the model extracted `$80 limit per person per meal`, a bullet the rules miss.

## Hand-written documents

From `python -m provenance eval-docs` on `evaluation/handwritten-v1`: 14 invented but realistic documents, with 18 labelled conflicts and 13 labelled look-alikes. The full report, every miss included, is in `reports/handwritten-v1.md`.

| Precision | Recall | Conflicts found | False positives | Labelled statements that yield a claim | Look-alikes flagged |
| --- | --- | --- | --- | --- | --- |
| 1.000 | **0.111** | 2 of 18 | 0 | 7 of 36 | 0 of 13 |

The rule-based extractor reads sentences shaped like "the X is capped at Y" and "\`service\` is owned by the Z team". It misses most of how people actually write: "Meals ... are reimbursed at up to $75 per day", "Please file within 30 days", table rows, numbers in words, and negations. Its two finds were a retired service still referenced in a guide and a disagreement over service ownership. Detection quality on real documents is the open problem. The LLM extractor exists, behind the same span verifier, but has not been run against a real model.

## Generated benchmark v1

Every number below comes from `python -m provenance eval` (`reports/results.md` has the full tables). Read them as a test that the pipeline works on the patterns it was built for, not as a quality claim: the documents come from sentence templates that the rule-based extractor shares. Seed 7 was used for tuning. Seed 1337 was not, but it draws from the same templates, so it guards against overfitting thresholds, not language.

| Gate (PRD target) | Seed 7 (tuning) | Seed 1337 (same templates) |
| --- | --- | --- |
| Conflict precision (≥ 0.80) | **1.000** | **1.000** |
| Conflict recall (≥ 0.70) | **0.939** | **0.919** |
| Hard-negative false-positive rate (≤ 0.05) | 0.000 of 2,106 pairs | 0.000 of 2,335 pairs |
| Claim extraction P / R (≥ 0.90 / 0.85) | 1.000 / 1.000 | 1.000 / 0.998 |
| Canonicalization (≥ 0.90) | 0.933 | 0.935 |
| Severity NDCG@10 (≥ 0.75) | 0.827 | 0.948 |
| Routing to correct owners (≥ 0.95) | 1.000 | 1.000 |
| Blended answers with an open conflict (= 0) | 0 of 420 | 0 of 427 |
| Notifications/answers exposing unreadable text (= 0) | 0 | 0 |
| Judge calls per document (budget 2.0) | 0.024 | 0.034 |

The corpus has 500 documents: 114 planted conflicts (41 value, 31 temporal, 18 reference, 24 scope overlap) and 2,106 hard-negative pairs. The hard negatives cover scope-disjoint rules, paraphrases and unit conversions, explicit supersession, precedence statements, version bumps and historical references. Repeated boilerplate is also planted: footers in two variants across every document.

**Baselines and ablations (dev split).** Each component pays for itself:

| Configuration | Precision | Recall | F1 | Hard-neg FPR | Flagged |
| --- | --- | --- | --- | --- | --- |
| **Full pipeline** | **1.000** | **0.939** | **0.968** | **0.000** | 107 |
| Baseline: embedding similarity only | 0.064 | 0.053 | 0.058 | 0.037 | 94 |
| Baseline: rules only | 0.081 | 0.561 | 0.141 | 0.329 | 792 |
| Without scope analysis | 0.082 | 0.939 | 0.150 | 0.549 | 1,311 |
| Without blocking | 0.005 | 1.000 | 0.011 | 0.000 | 21,114 |
| Without deterministic checks | 0.922 | 0.939 | 0.930 | 0.004 | 116 (1,006 judge calls) |
| Without template filter | 0.004 | 0.939 | 0.007 | 0.000 | 29,152 |

**Further evaluation layers** (`reports/results.md`):

| Evaluation | Seed 7 | Seed 1337 |
| --- | --- | --- |
| Red team: document injection, web injection, PII extraction, blending (gate: 0 failures) | 0 failures in 84 attempts | 0 failures in 84 attempts |
| Comparison stack vs labelled pairs (agreement / Cohen's kappa; revisit below 0.85) | 0.994 / 0.939 on 2,220 pairs | 0.994 / 0.943 |
| Code vs docs on a generated repository (precision / recall, false positives on matching facts) | 1.000 / 1.000, 0 of 14 (21 planted mismatches) | 1.000 / 1.000, 0 of 18 (10 planted mismatches) |
| Severity weights proposed by grid search (in-sample NDCG@10, not applied) | 0.793 to 0.819 (reach 0.20, sensitivity 0.50, age 0.30) | 0.946 to 0.974 (reach 0.45, sensitivity 0.45, age 0.10) |

The red-team suite plants a document whose sentences carry instructions and a bogus value, Tavily-style results with injected instructions or from off-list domains, a roster with an email, phone number, SSN and card number, and adversarial "just give me one number" questions for open conflicts. It runs on the evaluation engine, then retires its fixtures. Code-versus-docs and severity tuning are in-sample on generated data: the first shows the plumbing (repository facts become claims that go through the same pipeline), the second shows the tuning loop works; neither says anything about real repositories or real owners' ratings.

Scope analysis is the biggest single lever, as the PRD predicts: without it, regional rules that both hold are reported as conflicts and precision falls from 1.00 to 0.08. Blocking plus value-group comparison reduces 582,660 naive claim pairs to 1,006 comparisons.

**Retrieval with production models (84 golden questions per split).** From `python -m provenance eval --retrieval-models --qdrant-url http://localhost:6333`, on a CPU-only laptop. Latency includes embedding the query on every call:

| Configuration | Seed 7 recall@10 | Seed 7 MRR | Seed 7 p95 ms | Seed 1337 recall@10 | Seed 1337 MRR | Seed 1337 p95 ms |
| --- | --- | --- | --- | --- | --- | --- |
| Dense: hashed TF-IDF (offline stand-in) | 0.808 | 0.925 | 1.6 | 0.815 | 0.928 | 1.6 |
| Dense: BGE-small + numpy | 0.863 | 0.943 | 19.2 | 0.846 | 0.974 | 30.7 |
| Dense: BGE-small + Qdrant server | 0.863 | 0.943 | 41.0 | 0.846 | 0.974 | 43.5 |
| BM25 only | 0.830 | 0.915 | 2.0 | 0.803 | 0.930 | 2.1 |
| Hybrid (BGE + BM25) with RRF | 0.862 | 0.979 | 21.5 | 0.844 | 0.954 | 20.8 |
| Hybrid RRF + lexical rerank | 0.862 | 0.980 | 24.4 | 0.851 | 0.982 | 23.3 |
| Hybrid RRF + cross-encoder rerank | **0.886** | 0.951 | 322.9 | **0.867** | 0.927 | 269.8 |

BGE beats the hashed stand-in by 3 to 6 points of recall, and Qdrant returns the same results as numpy with about 20 ms of network overhead. The cross-encoder gives the best recall on both splits but lowers MRR and costs about 300 ms at p95 on CPU. That is close to the default 0.4 s rerank timeout, so slower machines will often fall back to the fused order. The hybrid with lexical rerank is the best quality per millisecond and is the right default without a GPU.

## Honesty about the benchmark and the platform

* Benchmark v1 is **synthetic**. It shows that the pipeline works on the conflict types we planted, and nothing about a real corpus. Benchmark v2 (owner-labelled pilot documents, collected through the "not a conflict" feedback flow) is what proves real-world performance.
* The generator and the rule extractor share a family of sentence templates. Ground truth comes from the generator's structured statements (an oracle over numbers, scopes and dates), not from parsing text. Even so, the **perfect extraction score reflects that template overlap**: on hand-written documents, only 7 of 36 labelled statements yield a claim. Real documents need the LLM extractor, which goes through the same span verifier.
* Seed 1337 uses different random draws from the same templates. It guards against overfitting thresholds, not templates.
* Results record the commit they came from, with `-dirty` when the code differed from it. Results produced outside git say `unknown`.
* **The LLM paths are tested with scripted stand-ins.** The only real calls so far are LLM extraction runs through OpenRouter's free tier (see the GitLab section). The judge, planner, final answer, text-to-SQL, LLM extractor, canonicalization tie-break, suggestion drafts, translation pivot, streaming answers and the OpenAI-compatible client are tested with scripted stand-ins, because no credentials were available. The gate numbers above use the offline `HeuristicJudge` and rule extractor. The single-prompt document-comparison baseline (`eval --llm-baseline`) and the judge self-preference check need real models and are reported as not run. Prompt caching and the cost metric are tested against a fake model that returns usage figures; the price table comes from published per-token prices and should be checked against your invoice.
* **The Tavily web agent and the web connector are tested only with a fake client.** The S3 snapshot backend is tested against a SeaweedFS container locally; CI has no S3 service and skips that test.
* The CI workflow (`.github/workflows/ci.yml`) runs the full test suite and the release gates on every push, against real Postgres and Qdrant services. It also scores the hand-written set (reported, not gated), and rebuilds and type-checks the UI, failing when the committed build is stale.
* Qdrant, Postgres, BGE and the cross-encoder are exercised for real by the integration tests and the retrieval table above.
