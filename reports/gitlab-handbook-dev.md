Commit `bfd2402`.

## External evaluation: `evaluation/gitlab-handbook-dev`

10 documents, 25 claims extracted, 2 conflicts flagged (0 more suppressed). Labels: 11 conflicts, 10 look-alike non-conflicts.

| Precision | Recall | F1 | TP | FP | FN | Labelled statements with a claim | Non-conflicts flagged |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.500 | 0.091 | 0.154 | 1 | 1 | 10 | 2/22 | 0/10 |

Recall by labelled type: value 1/11.

### Missed conflicts

- **g02** (value): "$50 limit per person for lunch and $100 limit per person for dinner." (expenses-2023) vs "- $80 limit per person per meal.
- All Participants should be added" (expenses). no claim extracted from side A or side B.
- **g03** (value): "$100 per day.</td>" (expenses-2023) vs "Meals while traveling on Company business  are reimbursable, up to $120 USD (or local equivalent currency) per day." (expenses). no claim extracted from side A or side B.
- **g04** (value): "$15.00 per month." (expenses-2023) vs "Limit is set at $50.00 per month." (expenses). no claim extracted from side A or side B.
- **g05** (value): "Policy is set at $80, anything over that amount will still be considered for approval" (expenses-2023) vs "as well as business use. - Policy is set at $100 - claims above this amount will not be reimbursed." (expenses). no claim extracted from side A or side B.
- **g06** (value): "Policy is set at $50, anything over that amount will still be considered for approval" (expenses-2023) vs "vital to their position. - Policy is set at $100 - claims above this amount will not be reimbursed." (expenses). no claim extracted from side A or side B.
- **g07** (value): "Small purchases for marketing events which are under $2,500 USD" (expenses-2023) vs "Small purchases for marketing events which are under $5,000 USD" (expenses). no claim extracted from side A or side B.
- **g08** (value): "Ground Transportation (taxis, ubers) at $100 per round trip." (expenses-2023) vs "Ground Transportation (taxis, ubers) at $300 limit per round trip" (expenses). no claim extracted from side A or side B.
- **g09** (value): "Fuel, mileage, parking, tolls at $75 limit per day." (expenses-2023) vs "Parking and tolls  at $150 limit per day." (expenses). no claim extracted from side A or side B.
- **g10** (value): "Policy is set at $150 per year." (expenses-2023) vs "GitLab no longer reimburses personal VPN subscriptions" (expenses). no claim extracted from side A or side B.
- **g11** (value): "- $80 limit per person per meal.
- Tips are acceptable" (expenses) vs "Team meals of up to 20 people which should not exceed $100 per person" (corporate-credit-cards). no claim extracted from side A or side B.

### False positives

- temporal: "* The maximum monthly limit to be reimbursed is $5K USD (or local currency equivalent)." (expenses-2023) vs "Due to the nature of their roles, E-Group members have a maximum monthly limit to be reimbursed of $20K USD before additional approvals are required." (expenses).
