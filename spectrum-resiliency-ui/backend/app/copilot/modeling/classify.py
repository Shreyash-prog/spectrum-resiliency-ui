"""Subject-area and sensitivity classification for tables and columns, from names and comments (and nothing printed from the data).

Everything here is a heuristic, so every call carries evidence words and a confidence, and is labelled `inferred` unless a comment or a stated
definition says it outright (`verified`). Unknown stays `open`. Domain words are generic examples: the real catalog wins.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

CLASSES = ("public", "internal", "confidential", "restricted")

# (class, tag, regex on the column name or comment)
SENSITIVE: List[Tuple[str, str, str]] = [
    ("restricted", "credential", r"\b(passw\w*|pwd|secret|token|api_?key|credential)\b"),
    ("restricted", "card_number", r"\b(card_?(no|num\w*|number)|pan|cvv|cvc|credit_?card)\b"),
    ("restricted", "government_id", r"\b(ssn|social_?sec\w*|tax_?id|tin|national_?id|passport|driver\w*_?lic\w*)\b"),
    ("restricted", "health", r"\b(diagnos\w*|icd\d*|patient|mrn|medical\w*|prescri\w*|treatment|procedure_?cd|phi)\b"),
    ("restricted", "account_identifier", r"\b(iban|routing_?(no|num\w*)|account_?(no|num\w*|number)|acct_?(no|num\w*))\b"),
    ("restricted", "identity", r"\b(first_?name|last_?name|full_?name|given_?name|surname|birth\w*|dob|gender|ethnic\w*)\b"),
    ("restricted", "contact", r"\b(e_?mail|phone|mobile|msisdn|fax|address\w*|street|zip\w*|postal\w*|city)\b"),
    ("restricted", "location", r"\b(lat\w*|lon\w*|geo\w*|gps|ip_?addr\w*|imei|imsi|device_?id)\b"),
    ("confidential", "financial", r"\b(amount|amt|balance|revenue|price|rate|premium|salary|income|cost|charge|fee|payment|invoice|tax)\b"),
    ("confidential", "usage", r"\b(usage|call_?detail|cdr|minutes|data_?mb|sms|session)\b"),
]

# subject area keywords: general first, then domain packs
GENERAL_AREAS: List[Tuple[str, str]] = [
    ("Party and customer", r"\b(party|customer|cust|client|person|member|contact|subscriber|insured|patient)\b"),
    ("Account and agreement", r"\b(account|acct|agreement|contract|policy|subscription|loan)\b"),
    ("Product and offer", r"\b(product|offer|plan|package|catalog|sku|coverage|rate_?plan)\b"),
    ("Order and provisioning", r"\b(order|provision\w*|request|work_?order|activation)\b"),
    ("Usage and events", r"\b(usage|event|cdr|call|session|transaction|txn|visit|encounter|log)\b"),
    ("Billing and finance", r"\b(bill\w*|invoice|payment|ledger|gl|journal|revenue|premium|claim_?pay\w*|charge)\b"),
    ("Network and assets", r"\b(network|element|node|site|asset|device|equipment|inventory|facility)\b"),
    ("Care and incidents", r"\b(ticket|incident|case|complaint|care|support|claim)\b"),
    ("Reference data", r"\b(ref|lookup|lkp|code|type|status|dim_?date|calendar|country|currency|region)\b"),
    ("Risk and compliance", r"\b(risk|exposure|limit|compliance|audit|kyc|aml|consent|privacy)\b"),
]
DOMAIN_AREAS: Dict[str, List[Tuple[str, str]]] = {
    "telco": [("Usage and events", r"\b(cdr|usage|call_?detail|data_?session|sms)\b"), ("Network and assets", r"\b(cell|tower|network_?element|node|circuit|headend|modem|cpe)\b"),
              ("Order and provisioning", r"\b(provision\w*|activation|install\w*|truck_?roll)\b")],
    "financial": [("Transactions and ledger", r"\b(txn|transaction|ledger|journal|posting|gl)\b"), ("Cards and payments", r"\b(card|payment|settle\w*|merchant)\b"),
                  ("Loans and credit", r"\b(loan|credit|collateral|delinq\w*|facility)\b"), ("Risk and exposure", r"\b(exposure|risk|limit|var|counterparty)\b")],
    "insurance": [("Policy and coverage", r"\b(policy|coverage|endorse\w*|underwrit\w*|rating)\b"), ("Claims and reserves", r"\b(claim|reserve|loss|adjust\w*|settle\w*)\b"),
                  ("Reinsurance", r"\b(reinsur\w*|treaty|cession)\b")],
    "healthcare": [("Clinical encounters", r"\b(encounter|visit|admission|discharge|episode)\b"), ("Orders and medications", r"\b(medic\w*|drug|prescri\w*|order|dose)\b"),
                   ("Labs and observations", r"\b(lab|observation|measure\w*|result|vital)\b"), ("Trials", r"\b(study|subject|trial|cohort|protocol)\b")],
}
DOMAIN_ALIASES = {"telco": "telco", "telecom": "telco", "cable": "telco", "financial": "financial", "bank": "financial", "banking": "financial", "finance": "financial",
                  "financial-services": "financial", "insurance": "insurance", "healthcare": "healthcare", "health": "healthcare", "life-sciences": "healthcare"}


def norm_domain(d: Optional[str]) -> str:
    return DOMAIN_ALIASES.get(str(d or "").strip().lower().replace(" ", "-"), "")


def _words(*parts: Any) -> str:
    """Lower-case text in two spellings (CUSTOMER_ACCOUNT as written, and as the words customer account) so word-boundary patterns see each word."""
    t = " ".join(str(p or "") for p in parts).lower().replace("-", "_")
    return t + " " + t.replace("_", " ")


def column_class(name: str, comment: str = "", domain: str = "") -> Dict[str, Any]:
    """Sensitivity of one column from its name and comment. Returns class, tags, evidence words, confidence and a label."""
    text = _words(name, comment)
    tags: List[str] = []
    cls = "internal"
    ev: List[str] = []
    for c, tag, rx in SENSITIVE:
        m = re.search(rx, text)
        if m:
            tags.append(tag)
            ev.append(m.group(0))
            if CLASSES.index(c) > CLASSES.index(cls):
                cls = c
    if not tags:
        return {"class": "internal", "tags": [], "evidence": [], "confidence": "low", "label": "open" if not comment else "inferred"}
    in_name = any(re.search(rx, _words(name)) for _c, t, rx in SENSITIVE if t in tags)
    in_comment = bool(comment) and any(re.search(rx, _words(comment)) for _c, t, rx in SENSITIVE if t in tags)
    conf = "high" if in_name and in_comment else "medium" if in_name or in_comment else "low"
    return {"class": cls, "tags": sorted(set(tags)), "evidence": sorted(set(ev)), "confidence": conf, "label": "verified" if in_comment and re.search(r"\b(contains|holds|stores|is the|personal|pii|phi)\b", _words(comment)) else "inferred"}


def table_area(name: str, comment: str = "", columns: Optional[List[str]] = None, domain: str = "") -> Dict[str, Any]:
    """Subject area of one table from its name, comment and column names. The name counts most."""
    d = norm_domain(domain)
    rules = DOMAIN_AREAS.get(d, []) + GENERAL_AREAS
    nm, cm, cols = _words(name), _words(comment), _words(*(columns or []))
    best: Tuple[int, str, List[str]] = (0, "", [])
    for area, rx in rules:
        hit_n, hit_c, hit_k = re.findall(rx, nm), re.findall(rx, cm), re.findall(rx, cols)
        score = 4 * len(hit_n) + 2 * len(hit_c) + len(set(hit_k))
        if score > best[0]:
            ev = sorted({(h if isinstance(h, str) else h[0]) for h in hit_n + hit_c + hit_k})
            best = (score, area, ev)
    if not best[0]:
        return {"area": "Unassigned", "evidence": [], "confidence": "low", "label": "open"}
    nm_hit = bool(re.search(dict(rules)[best[1]], nm))
    conf = "high" if nm_hit and best[0] >= 6 else "medium" if nm_hit or best[0] >= 4 else "low"
    return {"area": best[1], "evidence": best[2][:6], "confidence": conf, "label": "inferred"}


def entity_class(attr_classes: List[str]) -> str:
    return max(attr_classes or ["internal"], key=lambda c: CLASSES.index(c) if c in CLASSES else 1)
