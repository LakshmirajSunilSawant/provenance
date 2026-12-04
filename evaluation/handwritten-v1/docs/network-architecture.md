---
title: Network Architecture Overview
type: architecture
owner_team: Platform
owner_ids: [plat]
access_groups: [all-staff]
effective_date: 2026-04-01
---
# Network Architecture Overview

How traffic gets into, around and out of the Halden network.

## Remote access

`vpn-legacy` was decommissioned on 2025-10-31 and replaced by `zt-gateway`, our zero-trust access proxy. `zt-gateway` is run by the Platform team.

## Payments path

Card traffic enters through `pay-edge`, which forwards to `pay-router`. The old `ledger-v1` service was shut down on 2025-06-30; all postings now go to `ledger-core`.

## Ownership

`pay-router` is owned by the Payments team. `ledger-core` is maintained by the Payments team as well.
