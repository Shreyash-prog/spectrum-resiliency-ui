"""
Request engines (v6.0): the four stages every message goes through before Claude starts and after it ends.

  inference      what is being asked -- every ask in the message (there may be several: QA SQL for extract A,
                 the load logic for A, a dashboard for extract B, a change to the PDF from earlier), each with its
                 subject, its constraints, the artifact it refers back to (named or not), and what it depends on
  planning       the work packages that deliver the asks, ordered accuracy > time > cost: verify first, data once
                 per subject, ONE question round, independent builds side by side, edits on the exact version, a
                 curation pass at the end; the merged budget the orchestrator and the MCP server enforce
  communication  one brief per package written in the words its engine understands: the rewritten standalone
                 request, the exact tool sequence with the inputs filled in (dataset names, doc ids, report ids,
                 formats), what the engine must hand back
  curation       the contract for the answer: which artifact each ask must produce, how the answer is grouped,
                 the coverage audit (in-run through the `curate` tool, post-run in the runner with one bounded
                 continuation when an ask was left undelivered)

The ledger (ledger.py) is what the inference resolves references against: everything this conversation produced
or received (documents, dashboards, visuals, charts, files, datasets, uploads, previous questions).

Everything is deterministic (no model calls); the database is touched only through the existing read helpers.
Nothing here widens what the tools may do: the SQL guard stays SELECT-only.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

log = logging.getLogger("daa.request")


def analyze(question: str, understanding: Optional[Dict[str, Any]], constraints: Dict[str, Any], task_types: List[str],
            docs: List[Dict[str, Any]], user_id: int, conversation_id: int, history_messages: int = 0,
            prior: Optional[Dict[str, Any]] = None, ledger: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Inference + planning + communication + curation contract for one message. Returns the request map kept in
    the brief under "request". Never raises: a failure leaves a one-ask map built from the understanding."""
    from . import communication, curation, inference, ledger as _ledger, planning
    led = ledger if ledger is not None else _ledger.collect(user_id, conversation_id, history_messages)
    try:
        inf = inference.infer(question, understanding, constraints, task_types, docs, led, prior)
    except Exception as exc:  # noqa: BLE001
        log.warning("request inference failed: %s", exc)
        inf = inference.fallback(question, understanding, constraints, task_types, docs)
    try:
        work = planning.plan(inf, understanding, constraints, docs)
    except Exception as exc:  # noqa: BLE001
        log.warning("request planning failed: %s", exc)
        work = planning.fallback(inf)
    try:
        briefs = communication.engine_briefs(inf, work, understanding, constraints, docs, led)
    except Exception as exc:  # noqa: BLE001
        log.warning("engine briefs failed: %s", exc)
        briefs = []
    try:
        contract = curation.contract(inf, work)
    except Exception as exc:  # noqa: BLE001
        log.warning("curation contract failed: %s", exc)
        contract = {"expected": [], "answer_outline": []}
    return {"asks": inf["asks"], "multi": inf["multi"], "shared": inf.get("shared") or {}, "questions": inf.get("questions") or [],
            "unresolved": inf.get("unresolved") or [], "summary": inf.get("summary") or "", "ledger": _ledger.summary(led),
            "work": work, "engine_briefs": briefs, "contract": contract}
