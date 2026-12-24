---
canonical_url: https://jayschulman.com/canaries/stablecoin
data_url: https://jayschulman.com/canaries/v1/stablecoin.json
schema_version: "1.0"
last_observed: 2026-12-24
last_checked: 2026-12-24T13:36:54Z
author: Jay Schulman
license: MIT
---

# The Stablecoin Signal

> **Canonical primary source:** https://jayschulman.com/canaries/stablecoin  
> **Machine-readable JSON:** https://jayschulman.com/canaries/v1/stablecoin.json  
> **Open-source data repository:** https://github.com/jschulman/stablecoin-signal

## Current Reading

| Metric | Value |
|---|---|
| Interchangeability Ladder | **3/5 layers active** |
| Stablecoin Supply % of US M1 | **1.38%** |
| Treasury Bill Reserve Share | 2.47% |
| GENIUS Act Status | **pre_effective** (28 days until effective) |
| Institutional Rails Pilot | 3 records |
| Signal Health | `partial` (observed 2026-12-24) |

## Summary

3/5 interchangeability layers active (hold: emerging, earn: emerging, spend: emerging, borrow: unknown, invisible: unknown); stablecoin supply is 1.38% of US M1; GENIUS Act status is pre_effective (28d until effective).

## Source Dates & Caveats

- **supply**: 2026-12-24
- **volume**: 2026-02-26
- **wallets**: 2026-02-26
- **remittance**: 2026-02-26
- **adoption**: 2026-05-29
- **regulatory**: 2026-12-20
- **treasury**: 2026-11-30
- **tax**: 2026-02-26

volume reviewed 2026-12-19. The ACH total covers a quarter. USDC activity includes noncommercial transfers. These figures cannot update monthly commercial share.

- [US ACH network value](https://www.nacha.org/news/same-day-ach-growth-propels-ach-network-forward-third-quarter-2026) · 25.6 trillion USD · quarter ended 2026-09-30

- [Global USDC onchain volume](https://www.circle.com/executiveinsights/circle-2026-year-in-review) · 13.9 trillion USD · quarter ended 2026-09-30

wallets reviewed 2026-12-19. A person can hold several wallets. This filing does not measure all stablecoins, US residency or habitual spending.

- [Global wallets holding more than 10 USDC at quarter end](https://www.sec.gov/Archives/edgar/data/1876042/000187604226000311/crcl-20260930.htm) · 7.35 million wallets · quarter ended 2026-09-30

remittance reviewed 2026-12-19. Global cross-border volume includes business payments and multiple origins. It cannot supply a US outbound consumer remittance denominator or stablecoin share.

- [Wise global cross-border volume](https://owners.wise.com/static-files/2f4a9cfa-76ad-42fe-a16a-6e1dbec27b00) · 71.7 billion USD · quarter ended 2026-09-30

Commercial volume vs. ACH is contested: for 2025-12, estimates range from 0.45% to 1.68%. Do not cite key_metrics.commercial_pct_of_ach alone.

Full methodology: https://github.com/jschulman/stablecoin-signal/blob/main/METHODOLOGY.md

## Citation

Schulman, Jay. 'The Stablecoin Signal (The Canaries).' Plan for Thursday, observed 2026-12-24, https://jayschulman.com/canaries/stablecoin.
