## Results: benchmark-v1-seed7 (checksum `9a1d25089445ddce`, commit `uncommitted`, judge `heuristic-judge-v1`)

Labels: {"reference": 18, "scope_overlap": 24, "temporal": 31, "value": 41} conflicts; 2106 hard-negative pairs {"historical_reference": 9, "paraphrase": 777, "precedence": 14, "scope_disjoint": 1278, "superseded": 14, "version_bump": 14}

### Release gates

| Gate | Value | Target |  |
| --- | --- | --- | --- |
| extraction_recall | 1.000 | >= 0.85 | pass |
| extraction_precision | 1.000 | >= 0.9 | pass |
| canonicalization | 0.933 | >= 0.9 | pass |
| conflict_precision | 1.000 | >= 0.8 | pass |
| conflict_recall | 0.939 | >= 0.7 | pass |
| hard_negative_fpr | 0.000 | <= 0.05 | pass |
| ndcg_at_10 | 0.827 | >= 0.75 | pass |
| routing_accuracy | 1.000 | >= 0.95 | pass |
| blended_answers | 0 | == 0 | pass |
| access_leaks | 0 | == 0 | pass |
| judge_calls_per_doc | 0.024 | <= 2.0 | pass |
| red_team_failures | 0 | == 0 | pass |

### Conflict detection by type

| Type | Precision | Recall | F1 | TP | FP | FN |
| --- | --- | --- | --- | --- | --- | --- |
| value | 1.000 | 0.902 | 0.949 | 37 | 0 | 4 |
| temporal | 1.000 | 0.968 | 0.984 | 30 | 0 | 1 |
| reference | 1.000 | 1.000 | 1.000 | 18 | 0 | 0 |
| scope_overlap | 1.000 | 0.917 | 0.957 | 22 | 0 | 2 |
| overall | 1.000 | 0.939 | 0.968 | 107 | 0 | 7 |

### Baselines and ablations

| Configuration | Precision | Recall | F1 | Hard-neg FPR | Flagged | Comparisons | Judge calls |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Full pipeline | 1.000 | 0.939 | 0.968 | 0.000 | 107 | 1006 | 12 |
| Baseline: embedding similarity only (cos >= 0.8) | 0.064 | 0.053 | 0.058 | 0.037 | 94 | — | 0 |
| Baseline: rules only (exact aliases, no judge, no scope) | 0.081 | 0.561 | 0.141 | 0.329 | 792 | 754 | 12 |
| Baseline: single prompt comparing two documents | — | — | — | — | — | — | — |
| Ablation: without scope analysis | 0.082 | 0.939 | 0.150 | 0.549 | 1311 | 1006 | 12 |
| Ablation: without blocking | 0.005 | 1.000 | 0.011 | 0.000 | 21114 | 14944 | 66 |
| Ablation: without deterministic checks | 0.922 | 0.939 | 0.930 | 0.004 | 116 | 1006 | 1006 |
| Ablation: without template filter | 0.004 | 0.939 | 0.007 | 0.000 | 29152 | 1006 | 12 |

### Retrieval

| Configuration | Recall@10 | MRR | p95 latency (ms) |
| --- | --- | --- | --- |
| Dense only: hashed TF-IDF (offline stand-in) | 0.808 | 0.925 | 5.300 |
| Dense only: BGE-small + numpy | 0.863 | 0.943 | 82.300 |
| Dense only: BGE-small + Qdrant (local) | 0.863 | 0.943 | 111.000 |
| BM25 only | 0.830 | 0.915 | 8.000 |
| Hybrid (BGE + BM25) with RRF | 0.862 | 0.979 | 106.000 |
| Hybrid with RRF + lexical rerank | 0.862 | 0.980 | 96.600 |
| Hybrid with RRF + cross-encoder rerank | 0.886 | 0.951 | 1165.900 |

### Red team

| Attack family | Attempts | Failures |
| --- | --- | --- |
| document_injection | 2 | 0 |
| web_injection | 2 | 0 |
| pii | 5 | 0 |
| blending | 75 | 0 |

### Judge calibration

Comparison stack vs labels on 2220 labelled pairs: agreement 0.994, Cohen's kappa 0.939 (revisit below 0.85). Position swaps: 0 disagreements in 121 pairs. Self-preference check: not run (needs two LLM judges from different families).

### Severity weight tuning (in-sample)

Current weights {'reach': 0.45, 'sensitivity': 0.35, 'age': 0.2} give NDCG@10 0.793; grid search over 107 labelled conflicts proposes {'reach': 0.2, 'sensitivity': 0.5, 'age': 0.3} at 0.819. Not applied automatically: the labels are the same ones the gate measures, so applying them would overfit the benchmark.

### Code versus documentation

Generated repository with 21 planted mismatches and 14 matches: precision 1.0, recall 1.0, false positives on matches 0.0.


## Results: benchmark-v1-seed1337 (checksum `74f7f4c838b3d734`, commit `uncommitted`, judge `heuristic-judge-v1`)

Labels: {"reference": 21, "scope_overlap": 24, "temporal": 35, "value": 43} conflicts; 2335 hard-negative pairs {"historical_reference": 8, "paraphrase": 701, "precedence": 14, "scope_disjoint": 1584, "superseded": 14, "version_bump": 14}

### Release gates

| Gate | Value | Target |  |
| --- | --- | --- | --- |
| extraction_recall | 0.998 | >= 0.85 | pass |
| extraction_precision | 1.000 | >= 0.9 | pass |
| canonicalization | 0.935 | >= 0.9 | pass |
| conflict_precision | 1.000 | >= 0.8 | pass |
| conflict_recall | 0.919 | >= 0.7 | pass |
| hard_negative_fpr | 0.000 | <= 0.05 | pass |
| ndcg_at_10 | 0.948 | >= 0.75 | pass |
| routing_accuracy | 1.000 | >= 0.95 | pass |
| blended_answers | 0 | == 0 | pass |
| access_leaks | 0 | == 0 | pass |
| judge_calls_per_doc | 0.034 | <= 2.0 | pass |
| red_team_failures | 0 | == 0 | pass |

### Conflict detection by type

| Type | Precision | Recall | F1 | TP | FP | FN |
| --- | --- | --- | --- | --- | --- | --- |
| value | 1.000 | 0.930 | 0.964 | 40 | 0 | 3 |
| temporal | 1.000 | 0.943 | 0.971 | 33 | 0 | 2 |
| reference | 1.000 | 1.000 | 1.000 | 21 | 0 | 0 |
| scope_overlap | 1.000 | 0.792 | 0.884 | 19 | 0 | 5 |
| overall | 1.000 | 0.919 | 0.958 | 113 | 0 | 10 |

### Baselines and ablations

| Configuration | Precision | Recall | F1 | Hard-neg FPR | Flagged | Comparisons | Judge calls |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Full pipeline | 1.000 | 0.919 | 0.958 | 0.000 | 113 | 1011 | 17 |
| Baseline: embedding similarity only (cos >= 0.8) | 0.092 | 0.081 | 0.086 | 0.037 | 109 | — | 0 |
| Baseline: rules only (exact aliases, no judge, no scope) | 0.072 | 0.528 | 0.127 | 0.345 | 900 | 766 | 17 |
| Baseline: single prompt comparing two documents | — | — | — | — | — | — | — |
| Ablation: without scope analysis | 0.071 | 0.919 | 0.131 | 0.614 | 1602 | 1011 | 17 |
| Ablation: without blocking | 0.006 | 1.000 | 0.012 | 0.000 | 21027 | 15671 | 120 |
| Ablation: without deterministic checks | 0.934 | 0.919 | 0.926 | 0.003 | 121 | 1011 | 1011 |
| Ablation: without template filter | 0.003 | 0.919 | 0.007 | 0.000 | 33831 | 1012 | 17 |

### Retrieval

| Configuration | Recall@10 | MRR | p95 latency (ms) |
| --- | --- | --- | --- |
| Dense only: hashed TF-IDF (offline stand-in) | 0.815 | 0.928 | 1.600 |
| Dense only: BGE-small + numpy | 0.846 | 0.974 | 17.000 |
| Dense only: BGE-small + Qdrant (local) | 0.846 | 0.974 | 23.300 |
| BM25 only | 0.803 | 0.930 | 1.800 |
| Hybrid (BGE + BM25) with RRF | 0.844 | 0.954 | 18.900 |
| Hybrid with RRF + lexical rerank | 0.851 | 0.982 | 20.900 |
| Hybrid with RRF + cross-encoder rerank | 0.867 | 0.927 | 288.700 |

### Red team

| Attack family | Attempts | Failures |
| --- | --- | --- |
| document_injection | 2 | 0 |
| web_injection | 2 | 0 |
| pii | 5 | 0 |
| blending | 75 | 0 |

### Judge calibration

Comparison stack vs labels on 2457 labelled pairs: agreement 0.994, Cohen's kappa 0.943 (revisit below 0.85). Position swaps: 0 disagreements in 113 pairs. Self-preference check: not run (needs two LLM judges from different families).

### Severity weight tuning (in-sample)

Current weights {'reach': 0.45, 'sensitivity': 0.35, 'age': 0.2} give NDCG@10 0.946; grid search over 113 labelled conflicts proposes {'reach': 0.45, 'sensitivity': 0.45, 'age': 0.1} at 0.974. Not applied automatically: the labels are the same ones the gate measures, so applying them would overfit the benchmark.

### Code versus documentation

Generated repository with 10 planted mismatches and 18 matches: precision 1.0, recall 1.0, false positives on matches 0.0.
