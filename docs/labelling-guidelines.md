# Labelling guidelines

These guidelines apply to every label that enters benchmark v2: owner decisions
collected during a pilot, reviewed "not a conflict" feedback, and failure-loop
cases. They exist so that two people labelling the same pair reach the same
answer, and so that disagreement is measured instead of hidden.

## What counts as a conflict

Two claims conflict when **all** of the following hold:

1. They are about the same entity (the same policy attribute, service or
   price), after canonicalisation.
2. Their scopes overlap: some employee, region, tier or environment is covered
   by both. "EU employees" and "US employees" do not overlap; "all employees"
   and "EU employees" do.
3. Both are in force on the same date. A newer version that explicitly
   supersedes an older one is not a conflict; it is history.
4. Their values cannot both be true. "$75 per day" and "75 dollars a day"
   agree. "3 years" and "36 months" agree.

Label the **type** as:

| Type | When |
| --- | --- |
| value | Same scope, same time, different values. |
| temporal | One side is an older value still published after a newer one took effect. |
| reference | A document tells people to use a service that another document says is retired or renamed. |
| scope_overlap | The scopes overlap only partly and nothing says which rule wins for the overlap. |
| code_vs_doc | A repository fact (configuration value, CODEOWNERS entry, deployment manifest) disagrees with documentation. |

## What is not a conflict

* Different scopes that do not overlap (EU vs US, Enterprise vs Starter tier).
* A sentence that states a precedence rule ("where this policy differs from the
  handbook, this policy applies"): label the pair as not a conflict and note
  the precedence sentence.
* Boilerplate repeated across many documents (document control footers,
  generic disclaimers).
* Historical mentions ("previously, jobs ran on old-batch").
* Rounding or unit differences that express the same value.

## Impact rating (0-3)

Owners rate how much a conflict matters; ratings tune the severity weights.

| Rating | Meaning |
| --- | --- |
| 0 | Nobody would act differently whichever side they read. |
| 1 | Minor: small amounts, rarely read pages, easy to correct afterwards. |
| 2 | High: money, security or compliance exposure, or a widely read page. |
| 3 | Critical: people are acting on the wrong value now, or a regulator would care. |

## Process

1. Every "not a conflict" decision creates a **proposed** label.
2. One in five proposed labels (chosen deterministically from the label id) is
   **double-labelled**. The first review cannot come from the person who
   flagged the item, and the second must come from someone else again.
3. Single-labelled items are accepted or rejected by one review. Double-labelled
   items are accepted when both reviews accept, rejected when both reject, and
   **disputed** otherwise. Disputed and unreviewed items never enter the
   benchmark.
4. Agreement on double-labelled items is reported weekly as raw agreement and
   Cohen's kappa (`GET /v1/feedback/agreement`, Operations view). Kappa below
   0.6 means these guidelines are unclear: discuss the disputed items and amend
   this document before labelling more.

## Anonymisation

Benchmark v2 exports (`provenance benchmark-v2`, `GET /v1/benchmarks/v2`)
mask personal data, replace people and team names with stable placeholders
(`person-1`, `team-1`) and source titles with their type and a number. Entity
names and values stay: they are what the labels are about. If an entity name
itself is confidential, exclude the item rather than editing it.
