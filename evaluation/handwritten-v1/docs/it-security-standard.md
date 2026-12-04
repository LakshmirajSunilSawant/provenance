---
title: IT Security Standard
type: policy
owner_team: Security
owner_ids: [sec]
access_groups: [all-staff]
effective_date: 2026-01-20
---
# IT Security Standard

This standard sets the minimum controls for every company laptop, account and service.

## Accounts

Multi-factor authentication is required on every account that supports it. Passwords must be at least 14 characters long. We no longer force periodic password changes; you change a password only when there is reason to believe it was exposed.

## Access reviews

Managers review who has access to the systems they own every quarter. Access for people who leave the company is removed within 4 hours of their last day.

## Devices

Laptops are replaced on a 36-month cycle for engineering and 48 months for all other roles. Disk encryption must stay enabled at all times.

## Secrets

API keys and service credentials are rotated at least every 90 days, and immediately after anyone with access leaves the team.

## Remote access

Remote access to internal systems goes through `zt-gateway`. Connect with the Halden Access client; there is no separate VPN.
