---
name: domain-financial-services
description: Financial services domain pack: banking and payments subject areas, entities, keys, KPIs, PCI-DSS, SOX, BCBS 239 and AML-KYC tagging, BIAN and FIBO references.
surfaces: agent, standalone, s2tm
version: 1
---

# Domain Financial Services

## When to use
- A bank, lender, payments or capital-markets model, mapping, categorisation or control question.

## Steps
1. Find the real tables first; map them to the areas below; mark unknowns {open}.
2. Check lineage and reconciliation needs: regulatory reporting needs traceable, reconciled numbers with an owner.
3. Tag sensitive columns with the notes below and say which control each supports.

## Subject areas
- Party and customer (KYC); accounts and deposits; loans and credit; cards and payments; transactions and ledger; products and pricing; collateral; risk and exposure; treasury and trading; finance and general ledger; regulatory reporting; fraud and AML.

## Core entities and keys (generic examples)
- Party (party id), account (account number), agreement or loan (agreement id), transaction (transaction id, value date), card (tokenised card id), instrument (instrument id), counterparty, exposure, ledger entry (journal id), limit, collateral item.
- Reference data: currency, product type, transaction type, country and region, rating, day-count and calendar, account status.

## KPIs
- Balances and flows, net interest margin, delinquency and loss rates, exposure by counterparty, liquidity coverage, payment success rate, fraud rate, time to close the books, data-quality scores on critical figures.

## Regulatory and privacy notes
- PCI-DSS for card data: never store or move a full card number outside the protected zone; use tokens. SOX for financial reporting controls and change evidence. BCBS 239 for risk data aggregation: accuracy, completeness, timeliness, lineage. AML and KYC for identity and monitoring data.
- Tag: card numbers and account identifiers as restricted; identity documents as restricted; balances and positions as confidential; reference data as internal.

## Industry reference models to align with
- BIAN (service landscape) and FIBO (financial industry business ontology). Reference only; nothing here reproduces their text.
- Spectrum-specific, billing and usage entities named here (subscribers, accounts, services, usage events, network elements) are generic examples. The real catalog of the connection wins: check names with find_tables, describe_table and search_columns before relying on any of them.

## Output contract
- A subject-area matrix with sensitivity and control owner placeholders.
- Entities and relationships as a model with classification.
- Reconciliation and lineage expectations for regulated figures.

## Pitfalls
- Calling a figure regulatory-ready without a reconciliation and an owner.
- Mixing card numbers or account identifiers into analysis extracts.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
