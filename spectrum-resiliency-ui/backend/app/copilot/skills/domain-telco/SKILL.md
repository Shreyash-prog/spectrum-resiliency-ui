---
name: domain-telco
description: Telecom and cable domain pack: subject areas, core entities, business keys, KPIs, CPNI and privacy tagging, TM Forum references.
surfaces: agent, standalone, s2tm
version: 1
---

# Domain Telco

## When to use
- A telco or cable model, mapping, categorisation or KPI question: subscribers, accounts, services, usage, billing, network, care.

## Steps
1. Find the real tables first (find_tables, search_columns); map them to the subject areas below; mark anything you could not find as {open}.
2. Align names and relationships with the references, not with copied text; note where the site differs.
3. Tag sensitive columns with the privacy notes; flag any column that mixes identity and usage.

## Subject areas
- Customer and party; account and billing relationship; product and offer catalog; subscription and service; order and provisioning; usage and events; invoicing and payments; network and inventory; field operations; care and incidents; marketing and consent.

## Core entities and keys (generic examples)
- Party or customer (party id), account (account number), service or subscription (service id), product and offer (offer code), order (order id), usage event (event id, timestamp, service id), invoice (invoice number), payment, network element (element id), site or location (site id), incident or ticket (ticket id).
- Relationships: a party holds accounts; an account has services; a service consumes products and generates usage; usage rolls up to invoices; network elements serve sites and services.
- Reference data: service type, product family, status codes, rate plan, tax and jurisdiction, reason codes, channel, region and market.

## KPIs
- Active subscribers, gross adds, disconnects and churn, ARPU, usage volume by service, revenue by product, bill accuracy and disputes, order cycle time, network availability, mean time to repair, first-contact resolution, delivery and load SLA attainment.

## Regulatory and privacy notes
- Customer proprietary network information (CPNI): usage, call detail and service details tied to a person are restricted; GDPR and CCPA apply to identity, contact and location data; payment data follows the card-industry rules.
- Tag: identity and contact data as restricted personal data; usage and location tied to a person as restricted; billing amounts as confidential; network inventory as internal.

## Industry reference models to align with
- TM Forum Information Framework (SID), Business Process Framework (eTOM) and Open APIs. Reference only; nothing here reproduces their text.
- Spectrum-specific, billing and usage entities named here (subscribers, accounts, services, usage events, network elements) are generic examples. The real catalog of the connection wins: check names with find_tables, describe_table and search_columns before relying on any of them.

## Output contract
- A subject-area matrix: area, tables found, key, grain, sensitivity.
- Proposed entities and relationships as a model (model_from_catalog) with classification.
- Gaps and questions as {open}.

## Pitfalls
- Treating the generic example entities as the real schema.
- Joining usage to identity without a stated purpose and masking in lower environments.

Rules that always apply: read-only SELECT statements only; generated DDL and code are output only and are never executed; cite the Q-id or Jira key for every figure; label findings {verified}, {inferred} or {open}; say what is not established.
