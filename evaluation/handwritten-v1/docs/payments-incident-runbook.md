---
title: Payments Incident Runbook
type: runbook
owner_team: SRE
owner_ids: [sre]
access_groups: [all-staff]
effective_date: 2025-11-05
---
# Payments Incident Runbook

Use this when card authorisations fail or postings stop.

## Paging

Whoever is on call must acknowledge the page within 15 minutes. If nobody acknowledges, the page escalates to the secondary.

## Diagnosis

Check the `pay-router` dashboard first. If postings are stuck, inspect the queue depth on `ledger-v1` and restart its consumers.

## Contacts

`pay-router` is owned by the Checkout team; page them through the #checkout-oncall channel.
