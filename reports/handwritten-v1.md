Commit `76640ca`.

## External evaluation: `evaluation/handwritten-v1`

14 documents, 22 claims extracted, 2 conflicts flagged (0 more suppressed). Labels: 18 conflicts, 13 look-alike non-conflicts.

| Precision | Recall | F1 | TP | FP | FN | Labelled statements with a claim | Non-conflicts flagged |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1.000 | 0.111 | 0.200 | 2 | 0 | 16 | 7/36 | 0/13 |

Recall by labelled type: reference 1/2, scope_overlap 0/2, value 1/14.

### Missed conflicts

- **c01** (value): "Meals while travelling in the United States are reimbursed at up to $75 per day." (travel-expense-policy) vs "meals in the US are covered up to $60 a day" (employee-handbook). no claim extracted from side A or side B.
- **c02** (value): "Up to seventy-five dollars a day on US trips." (travel-faq) vs "meals in the US are covered up to $60 a day" (employee-handbook). no claim extracted from side A or side B.
- **c03** (value): "Submit every expense report within 30 days of the trip ending." (travel-expense-policy) vs "Submit your expenses within 45 days of returning." (employee-handbook). no claim extracted from side A or side B.
- **c04** (value): "Please file within 30 days." (travel-faq) vs "Submit your expenses within 45 days of returning." (employee-handbook). no claim extracted from side A or side B.
- **c05** (value): "claim 67 cents per mile" (travel-expense-policy) vs "The rate is 58 cents per mile" (travel-faq). no claim extracted from side A or side B.
- **c06** (scope_overlap): "Laptops are replaced on a 36-month cycle for engineering" (it-security-standard) vs "Laptops are refreshed every four years for all staff." (onboarding-guide). no claim extracted from side A or side B.
- **c07** (scope_overlap): "Engineers get a new laptop every 3 years" (employee-handbook) vs "Laptops are refreshed every four years for all staff." (onboarding-guide). no claim extracted from side A or side B.
- **c08** (value): "We no longer force periodic password changes" (it-security-standard) vs "Your password expires every 60 days" (onboarding-guide). no claim extracted from side A or side B.
- **c09** (value): "Passwords must be at least 14 characters long." (it-security-standard) vs "It must be at least 12 characters." (onboarding-guide). no claim extracted from side A or side B.
- **c11** (reference): "inspect the queue depth on `ledger-v1` and restart its consumers" (payments-incident-runbook) vs "The old `ledger-v1` service was shut down on 2025-06-30" (network-architecture). both sides extracted, not paired or judged consistent.
- **c13** (value): "must acknowledge the page within 15 minutes" (payments-incident-runbook) vs "Primary on-call engineers acknowledge pages within 5 minutes" (oncall-policy). no claim extracted from side A or side B.
- **c14** (value): "| Pro | $49 per seat per month | Unlimited seats |" (pricing-2026) vs "Pro costs $45 per seat each month" (sales-playbook). no claim extracted from side A or side B.
- **c15** (value): "| Enterprise | Custom | Minimum 50 seats |" (pricing-2026) vs "Enterprise starts at 25 seats" (sales-playbook). no claim extracted from side A or side B.
- **c16** (value): "We keep customer application logs for 90 days, then delete them." (data-retention-policy) vs "Customer application logs are available for six months" (support-handbook). no claim extracted from side A or side B.
- **c17** (value): "the first response to a support request will arrive within 30 minutes" (enterprise-sla) vs "Enterprise customers within 1 hour" (support-handbook). no claim extracted from side A or side B.
- **c18** (value): "receives a home office stipend of $300 per year" (employee-handbook) vs "receive a home office stipend of $500 per year" (remote-work-policy). no claim extracted from side A.
