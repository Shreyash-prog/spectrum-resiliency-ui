"""
Clarification questions and discrepancy checks.

Two sources of questions:

  * the engine (intake), before Claude starts: discrepancies between the request and what is actually there --
    "the attached zip" with nothing attached, "in UAT" while PROD is selected, a document that could not be read,
    tables that exist only in another database... Each finding has a severity: `note` (continue, and say so) or
    `stop` (nothing meaningful can be produced; ask first, at zero cost);
  * Claude, during the run, through the ask_user tool: open questions whose answer changes the result.

A question set is a small JSON file under the conversation's `questions/` folder:
  {set_id, source, status: pending|answered|skipped, questions: [...], answers: [...], origin: {...}}

Questions are multiple-choice whenever that is possible (the UI shows them above the composer); each option can
be marked recommended, and a free-text "other" is allowed. Questions that cannot be multiple-choice are listed
as open questions in the answer text instead (the tool tells Claude so).

Answer flow. The UI posts answers to /api/conversations/{id}/questions/{set_id}/answers. If the run that asked is
still waiting inside ask_user (bounded wait), the tool returns the answers and Claude continues in the same run.
Otherwise the UI sends the answers as the next message: the runner resumes the Claude session and the prompt
carries an "Answers to your questions" block, so nothing is re-asked and discovery is not repeated.

"No questions" mode: when the user says "don't ask questions / use your judgement / just do it", the intake sets
constraints.no_questions, discrepancies never stop the run (except a document task with no documents at all),
and ask_user returns at once telling Claude to decide and state its assumptions.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import documents
from .config import ConfigError, get_config

log = logging.getLogger("daa.clarify")

MAX_QUESTIONS = 6                         # v6.0: one round may carry the engine design questions (5) plus an open reference
MAX_OPTIONS = 6
KEYS = "ABCDEF"


# --------------------------------------------------------------------------- storage

def _dir(user_id: int, conversation_id: int) -> Path:
    return documents.conversation_dir(user_id, conversation_id, "questions")


def _path(user_id: int, conversation_id: int, set_id: str) -> Path:
    return _dir(user_id, conversation_id) / f"{re.sub(r'[^a-f0-9]', '', set_id)[:16] or 'x'}.json"


def _write(user_id: int, conversation_id: int, qset: Dict[str, Any]) -> None:
    p = _path(user_id, conversation_id, qset["set_id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(qset, default=str, ensure_ascii=False))
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def load(user_id: int, conversation_id: int, set_id: str) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(_path(user_id, conversation_id, set_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pending(user_id: int, conversation_id: int) -> Optional[Dict[str, Any]]:
    """The most recent unanswered question set of a conversation, if any."""
    try:
        files = sorted(_dir(user_id, conversation_id).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for p in files[:10]:
        try:
            q = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if q.get("status") == "pending":
            return q
    return None


# --------------------------------------------------------------------------- question sets

def set_id_for(questions: List[Dict[str, Any]]) -> str:
    """Deterministic id from the normalised questions, so the runner (which sees the tool call) and the MCP server
    (which handles it) name the same set without talking to each other."""
    return hashlib.sha1(json.dumps(questions, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def normalize(raw: Any) -> Dict[str, Any]:
    """Validate and normalise questions from Claude (or the engine).

    Accepts a JSON string or list; each item {"id"?, "question", "why"?, "options": [str | {"text", "recommended"?,
    "action"?}], "multi"?: bool, "allow_other"?: bool (default true), "recommendation"?: str}.
    Returns {"questions": [...], "open": [...], "errors": [...]}; open = questions without options (they go into the
    answer text, not the panel)."""
    errors: List[str] = []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            return {"questions": [], "open": [], "errors": [f"questions is not valid JSON: {exc}"]}
    if isinstance(raw, dict) and "questions" in raw:
        raw = raw["questions"]
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return {"questions": [], "open": [], "errors": ["questions must be a JSON list"]}
    out: List[Dict[str, Any]] = []
    open_qs: List[Dict[str, Any]] = []
    for i, item in enumerate(raw[:MAX_QUESTIONS + 3], start=1):
        if isinstance(item, str):
            item = {"question": item}
        if not isinstance(item, dict):
            errors.append(f"question {i} is not an object"); continue
        text = str(item.get("question") or item.get("text") or "").strip()
        if len(text) < 8:
            errors.append(f"question {i} has no text"); continue
        opts_raw = item.get("options") or item.get("choices") or []
        opts: List[Dict[str, Any]] = []
        for j, o in enumerate(opts_raw[:MAX_OPTIONS]):
            if isinstance(o, str):
                o = {"text": o}
            if not isinstance(o, dict):
                continue
            otext = str(o.get("text") or o.get("label") or "").strip()
            if not otext:
                continue
            opt = {"key": KEYS[j], "text": otext[:300], "recommended": bool(o.get("recommended"))}
            if isinstance(o.get("action"), dict):
                opt["action"] = {k: v for k, v in o["action"].items() if k in ("type", "env", "db", "note")}
            opts.append(opt)
        q = {"id": str(item.get("id") or f"q{i}")[:24], "question": text[:600], "why": str(item.get("why") or "")[:400],
             "options": opts, "multi": bool(item.get("multi")), "allow_other": bool(item.get("allow_other", True)),
             "recommendation": str(item.get("recommendation") or "")[:400]}
        rec = str(item.get("recommended") or "").strip()
        if rec and opts and not any(o["recommended"] for o in opts):
            for o in opts:
                if o["key"] == rec.upper() or o["text"].lower() == rec.lower():
                    o["recommended"] = True
        if opts:
            out.append(q)
        else:
            open_qs.append(q)
    if len(out) > MAX_QUESTIONS:
        errors.append(f"only the first {MAX_QUESTIONS} multiple-choice questions were kept")
        out = out[:MAX_QUESTIONS]
    return {"questions": out, "open": open_qs, "errors": errors}


def post(user_id: int, conversation_id: int, questions: List[Dict[str, Any]], source: str = "claude",
         origin: Optional[Dict[str, Any]] = None, intro: str = "", wait_sec: int = 0) -> Dict[str, Any]:
    """Create (or reuse) the question set file; returns the set."""
    sid = set_id_for(questions)
    existing = load(user_id, conversation_id, sid)
    if existing:
        return existing
    qset = {"set_id": sid, "source": source, "status": "pending", "questions": questions, "answers": [],
            "origin": origin or {}, "intro": intro[:600], "created_at": time.time(), "answered_at": None, "wait_sec": wait_sec}
    _write(user_id, conversation_id, qset)
    return qset


def answer(user_id: int, conversation_id: int, set_id: str, answers: List[Dict[str, Any]], skipped: bool = False) -> Optional[Dict[str, Any]]:
    qset = load(user_id, conversation_id, set_id)
    if not qset:
        return None
    by_id = {q["id"]: q for q in qset["questions"]}
    clean: List[Dict[str, Any]] = []
    for a in answers or []:
        if not isinstance(a, dict) or a.get("id") not in by_id:
            continue
        q = by_id[a["id"]]
        keys = a.get("choice") or []
        if isinstance(keys, str):
            keys = [keys]
        keys = [str(k).upper() for k in keys if str(k).upper() in {o["key"] for o in q["options"]}]
        other = str(a.get("other") or "").strip()[:1000]
        if not keys and not other:
            continue
        clean.append({"id": q["id"], "choice": keys, "texts": [o["text"] for o in q["options"] if o["key"] in keys], "other": other})
    qset["answers"] = clean
    qset["status"] = "skipped" if (skipped or not clean) else "answered"
    qset["answered_at"] = time.time()
    _write(user_id, conversation_id, qset)
    return qset


def mark(user_id: int, conversation_id: int, set_id: str, status: str) -> None:
    qset = load(user_id, conversation_id, set_id)
    if qset and qset.get("status") == "pending":
        qset["status"] = status
        qset["answered_at"] = time.time()
        _write(user_id, conversation_id, qset)


# v7.9: the set file carries the truth about the wait, so the UI never has to guess from its own clock
#   wait_until   when the tool stops waiting (epoch seconds); set by ask_user right after posting
#   deferred     the tool stopped waiting without answers (the answers, if any, go in as the next message)
#   delivered    the answers reached the agent (inside the wait, or with the next message)

def set_flags(user_id: int, conversation_id: int, set_id: str, **flags: Any) -> Optional[Dict[str, Any]]:
    qset = load(user_id, conversation_id, set_id)
    if not qset:
        return None
    qset.update({k: v for k, v in flags.items() if v is not None})
    _write(user_id, conversation_id, qset)
    return qset


def picked_up(qset: Optional[Dict[str, Any]], running: bool, now: Optional[float] = None) -> bool:
    """Will the run that asked read these answers itself? Only while it is running, inside the wait, and before the
    tool gave up (any answer written before the tool's last look is read by that look)."""
    if not qset or not running or qset.get("status") != "answered" or qset.get("deferred"):
        return False
    wu = qset.get("wait_until")
    return bool(wu) and (now or time.time()) < float(wu)


def undelivered(user_id: int, conversation_id: int, max_age_sec: float = 24 * 3600) -> Optional[Dict[str, Any]]:
    """The most recent answered set whose answers never reached the agent (answered after the tool stopped waiting,
    and the browser did not get to send them as a message). The next message carries them."""
    try:
        files = sorted(_dir(user_id, conversation_id).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    now = time.time()
    for p in files[:10]:
        try:
            q = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if q.get("status") == "answered" and not q.get("delivered") and q.get("answers") and now - float(q.get("answered_at") or 0) < max_age_sec:
            return q
    return None


def posted_since(user_id: int, conversation_id: int, since: float) -> Optional[Dict[str, Any]]:
    """The pending set the MCP server posted at or after `since` (the runner sees the ask_user call; the set file is
    the single source of its id and of the questions actually shown)."""
    q = pending(user_id, conversation_id)
    if q and float(q.get("created_at") or 0) >= since - 2.0:
        return q
    return None


def wait_for_answers(user_id: int, conversation_id: int, set_id: str, timeout_sec: float, poll: float = 0.5) -> Optional[Dict[str, Any]]:
    """Block (inside the MCP tool) until the set is answered/skipped or the timeout passes."""
    deadline = time.time() + max(0.0, timeout_sec)
    while True:
        q = load(user_id, conversation_id, set_id)
        if q and q.get("status") != "pending":
            return q
        if time.time() >= deadline:
            return None
        time.sleep(poll)


def recommended_answers(qset: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for q in qset["questions"]:
        rec = [o for o in q["options"] if o.get("recommended")]
        if rec:
            out.append({"id": q["id"], "choice": [rec[0]["key"]], "texts": [rec[0]["text"]], "other": ""})
    return out


def answers_text(qset: Dict[str, Any]) -> str:
    """Human/Claude readable rendering of a set's answers (used in the follow-up prompt and the chat message)."""
    by_id = {q["id"]: q for q in qset.get("questions", [])}
    lines = []
    for a in qset.get("answers", []):
        q = by_id.get(a["id"], {})
        chosen = "; ".join(f"{k}. {t}" for k, t in zip(a.get("choice", []), a.get("texts", [])))
        if a.get("other"):
            chosen = (chosen + " — " if chosen else "") + f"other: {a['other']}"
        lines.append(f"- {q.get('question', a['id'])} → {chosen}")
    if not lines:
        lines.append("- (no answers given: use your recommendations and state them)")
    return "\n".join(lines)


def tool_instruction(qset: Dict[str, Any], answered: bool, no_questions: bool = False, open_count: int = 0) -> str:
    if no_questions:
        return ("The user asked for no questions: nothing was shown. Decide using your recommendation for each question, "
                "continue, and list the assumptions you made under 'Assumptions' in the answer.")
    if answered:
        return "The user answered. Continue the analysis with these answers; do not ask them again."
    base = ("The questions are shown to the user, who has not answered within the wait. Finish this turn now: give what "
            "you have so far (clearly labelled as interim), list each question under 'Open questions' with the option you "
            "would take and why, and stop. Do not invent answers and do not call ask_user again this turn; the answers "
            "arrive as the next message and the session continues from here.")
    if open_count:
        base += f" {open_count} question(s) had no options: put them in the answer text under 'Open questions' as well."
    return base


# --------------------------------------------------------------------------- discrepancy checks (intake)

# The user clearly points at something THEY supply: attached, uploaded, this zip, "see attached"...
ATTACH_STRONG = re.compile(r"\b(attached|attachment|attaching|uploaded|upload(?:ing)?|enclosed|this zip|zip folder|zip file|the zip(?: file| folder)?|"
                           r"this file|these files|see attached|as attached|per the attached|in the attached|my file|my document|my workbook|my spreadsheet)\b", re.I)
# Nouns that only MIGHT point at a supplied file ("the document", "the pdf"): not enough on their own
ATTACH_WEAK = re.compile(r"\b(the files?|the documents?|this document|these documents|the spreadsheet|the workbook|the excel|the xlsx|the pdf|the docx|"
                         r"the word doc(?:ument)?|the screenshot|the image|the picture|the diagram|the csv|the sql file|the mapping doc(?:ument)?|the ddl)\b", re.I)
# A request to PRODUCE a document ("give me the pdf document for X", "create a PDF report", "build the excel") is not a reference to an upload
PRODUCE_DOC = re.compile(r"\b(give|send|create|generate|build|make|produce|export|write|prepare|draft|download|get|need|want|rebuild|redo|re-?create|convert)\b"
                         r"[^.?!\n]{0,60}\b(document|doc|pdf|report|file|excel|xlsx|docx|word|workbook|spreadsheet|deck|powerpoint|pptx|html)\b", re.I)
# Reading verbs aimed at a supplied file: with a weak noun these mean "the thing I uploaded"
READ_VERBS = re.compile(r"\b(summari[sz]e|read|review|check|analy[sz]e|open|extract|parse|compare|look at|go through|based on|according to|from|in|inside|use|using)\b"
                        r"[^.?!\n]{0,25}\b(the files?|the documents?|this document|these documents|the spreadsheet|the workbook|the excel|the xlsx|the pdf|the docx|the csv|the screenshot|the image)\b", re.I)


def points_at_supplied_file(question: str, history_messages: int = 0) -> bool:
    """Does the question point at a file the person supplies? Strong words always do (unless it is a produce-a-document request
    that says nothing stronger); weak nouns ("the document", "the pdf") only do when a reading verb governs them, it is not a
    produce-a-document request, and there are no earlier turns that could have produced the thing being talked about."""
    q = question or ""
    if ATTACH_STRONG.search(q):
        return True
    if PRODUCE_DOC.search(q):
        return False
    if history_messages > 0:
        return False
    return bool(READ_VERBS.search(q))


ATTACH_WORDS = ATTACH_STRONG   # kept for imports elsewhere: the strong form
ENV_WORDS = {"PROD": re.compile(r"\b(prod|production)\b", re.I), "UAT": re.compile(r"\buat\b", re.I), "DEV": re.compile(r"\b(dev|development)\b", re.I)}
NO_QUESTIONS = re.compile(r"\b(don'?t|do not|no need to|never|without)\s+(?:\w+\s+){0,3}(ask(?:ing)?|question)|\bno questions\b|\bno clarif|"
                          r"\buse your (?:own )?(?:judge?ment|discretion|best guess)|\bjust (?:do it|go ahead|proceed|analy[sz]e)\b|"
                          r"\bmake (?:reasonable |your own )?assumptions\b|\bassume (?:whatever|what you need)|\bno back[- ]and[- ]forth\b", re.I)
HISTORY_WORDS = re.compile(r"\b(previous (?:conversation|chat|analysis|question|answer)|earlier (?:conversation|chat|analysis)|last time|"
                           r"as (?:we|you) (?:discussed|did) (?:before|earlier)|the other (?:chat|conversation)|from before)\b", re.I)
TYPE_WORDS = {"zip": re.compile(r"\b(zip|zipped|archive|folder)\b", re.I), "xlsx": re.compile(r"\b(excel|xlsx|spreadsheet|workbook)\b", re.I),
              "pdf": re.compile(r"\bpdf\b", re.I), "docx": re.compile(r"\b(word doc(?:ument)?|docx)\b", re.I),
              "image": re.compile(r"\b(screenshot|image|picture|png|jpe?g|diagram image)\b", re.I), "csv": re.compile(r"\bcsv\b", re.I),
              "sql": re.compile(r"\b(sql file|ddl file|\.sql)\b", re.I)}
COUNT_WORDS = {"both": 2, "two": 2, "three": 3, "four": 4, "five": 5, "2": 2, "3": 3, "4": 4, "5": 5}


def no_questions_requested(text: str) -> bool:
    return bool(NO_QUESTIONS.search(text or ""))


def _doc_kind(d: Dict[str, Any]) -> str:
    name = str(d.get("file_name") or "").lower()
    mime = str(d.get("mime_type") or "")
    if mime.startswith("zip:"):
        return "zip-member"
    for k, exts in (("xlsx", (".xlsx", ".xlsm", ".xls")), ("pdf", (".pdf",)), ("docx", (".docx", ".doc")), ("csv", (".csv",)),
                    ("sql", (".sql",)), ("image", (".png", ".jpg", ".jpeg", ".gif", ".webp")), ("zip", (".zip",))):
        if name.endswith(exts):
            return k
    return "other"


def discrepancies(question: str, docs_this_message: List[Dict[str, Any]], all_docs: List[Dict[str, Any]], constraints: Dict[str, Any],
                  task_types: List[str], target: Any, context_ids: List[int], history_messages: int = 0,
                  is_answer: bool = False) -> List[Dict[str, Any]]:
    """Findings about the request vs what is there. Each: {code, severity: note|stop, text, suggestion?, question?}.
    `question` is a multiple-choice question (normalize() shape) shown when severity is stop (or when a choice helps)."""
    out: List[Dict[str, Any]] = []
    low = (question or "").lower()
    noq = bool(constraints.get("no_questions"))
    doc_task = any(t in task_types for t in ("etl_build", "change_impact", "sql_review", "qa_sql"))
    this_kinds = {_doc_kind(d) for d in docs_this_message}
    this_kinds |= {"zip"} if any(_doc_kind(d) == "zip-member" for d in docs_this_message) else set()
    mentions_attachment = points_at_supplied_file(question or "", history_messages)

    # 1. attachment mentioned, nothing attached
    if mentions_attachment and not docs_this_message and not is_answer:
        if all_docs:
            out.append({"code": "attachment_earlier", "severity": "note",
                        "text": f"The question refers to an attachment but nothing was attached to this message; {len(all_docs)} document(s) "
                                f"from earlier in this conversation are available ({', '.join(d['file_name'] for d in all_docs[:4])}"
                                + (" …" if len(all_docs) > 4 else "") + ").",
                        "suggestion": "Use the earlier documents and say so in the answer."})
        else:
            sev = "stop" if (doc_task or not noq) else "note"
            if noq and not doc_task:
                sev = "note"
            out.append({"code": "attachment_missing", "severity": sev,
                        "text": "The question refers to an attached file/zip/document, but nothing is attached to this message or this conversation.",
                        "suggestion": "Attach it and re-ask, or continue with the database only.",
                        "question": {"id": "attachment", "question": "You mentioned an attachment, but none was uploaded. How should I proceed?",
                                     "options": [{"text": "I'll attach it now — re-run once it is uploaded", "recommended": True, "action": {"type": "attach"}},
                                                 {"text": "Continue without it, using only the database", "action": {"type": "resend", "note": "Continue without the attachment; use the database only and say what could not be checked."}},
                                                 {"text": "Cancel this question", "action": {"type": "cancel"}}],
                                     "allow_other": True}})
    # 2. attachment type / count mismatch
    if docs_this_message and not is_answer:
        for kind, rx in TYPE_WORDS.items():
            if rx.search(question or "") and kind not in this_kinds and not (kind == "zip" and "zip-member" in this_kinds):
                have = ", ".join(sorted(k for k in this_kinds if k != "zip-member")) or "other"
                out.append({"code": "attachment_type", "severity": "note",
                            "text": f"The question mentions a {kind} but the attached document(s) are of type {have}.",
                            "suggestion": "Work with what is attached and say so; ask for the missing file only if the task depends on it."})
                break
        m = re.search(r"\b(both|two|three|four|five|2|3|4|5)\s+(?:\w+\s+){0,2}?(files|documents|spreadsheets|attachments|workbooks|pdfs|images|screenshots)\b", low)
        if m:
            n_said = COUNT_WORDS.get(m.group(1), 0)
            n_have = len([d for d in docs_this_message if _doc_kind(d) != "zip-member"]) or len(docs_this_message)
            if n_said and n_said != n_have:
                out.append({"code": "attachment_count", "severity": "note",
                            "text": f"The question speaks of {n_said} {m.group(2)}, but {n_have} were attached.",
                            "suggestion": "List what was received and continue with it."})
    # 3. unreadable documents
    if docs_this_message:
        bad = [d for d in docs_this_message if str(d.get("status") or d.get("extract_status")) in ("FAILED", "UNSUPPORTED")]
        if bad and len(bad) == len(docs_this_message):
            out.append({"code": "documents_unreadable", "severity": "note" if noq else "stop",
                        "text": "None of the attached documents could be read (" + ", ".join(d["file_name"] for d in bad[:4]) + ").",
                        "suggestion": "Attach a readable format (xlsx/docx/pdf/csv/sql/txt/png) or continue with the database only.",
                        "question": {"id": "unreadable", "question": "The attached document(s) could not be read. How should I proceed?",
                                     "options": [{"text": "I'll attach a readable version (Excel/Word/PDF/CSV/SQL/text/image)", "recommended": True, "action": {"type": "attach"}},
                                                 {"text": "Continue with the database only", "action": {"type": "resend", "note": "The attachments could not be read; continue with the database only."}},
                                                 {"text": "Cancel", "action": {"type": "cancel"}}]}})
        elif bad:
            out.append({"code": "documents_partly_unreadable", "severity": "note",
                        "text": "Some attached documents could not be read: " + ", ".join(d["file_name"] for d in bad[:4]) + ".",
                        "suggestion": "Say which ones were skipped."})
    # 4. environment named in the question differs from the selected target
    named = [env for env, rx in ENV_WORDS.items() if rx.search(question or "")]
    # "dev" also matches "developer"; require the word next to an environment-ish noun for DEV
    if "DEV" in named and not re.search(r"\b(dev|development)\s+(env(?:ironment)?|edw|ods|database|db|instance)\b|\bin dev\b|\bon dev\b", low):
        named.remove("DEV")
    if named and target is not None and target.env not in named and not is_answer:
        want = named[0]
        try:
            other = get_config().target(want, target.db)
        except ConfigError:
            other = None
        if other is not None:
            text = f"The question names {want} but {target.env}/{target.db} is selected."
            if noq:
                out.append({"code": "env_mismatch", "severity": "note", "text": text, "suggestion": f"Running on {target.env}/{target.db} as selected; state it in the answer."})
            else:
                out.append({"code": "env_mismatch", "severity": "stop", "text": text,
                            "question": {"id": "env", "question": f"You mentioned {want}, but {target.env} · {target.db} is selected. Where should I run this?",
                                         "options": [{"text": f"Run on {want} · {target.db}", "recommended": True, "action": {"type": "resend", "env": want, "db": target.db}},
                                                     {"text": f"Keep {target.env} · {target.db}", "action": {"type": "resend", "note": f"Run on {target.env}/{target.db} as selected."}}],
                                         "allow_other": False}})
        else:
            out.append({"code": "env_not_available", "severity": "note", "text": f"The question names {want}, which is not an available environment for {target.db}; running on {target.env}.",
                        "suggestion": "Say so in the answer."})
    # 5. refers to earlier work but no context chosen
    if HISTORY_WORDS.search(question or "") and not context_ids and history_messages < 2:
        out.append({"code": "history_reference", "severity": "note",
                    "text": "The question refers to an earlier conversation or analysis, but no context conversation was selected and this conversation has no earlier turns.",
                    "suggestion": "Say what cannot be seen and suggest the context picker (the arrows button next to the paperclip)."})
    # 6. conflicting constraints
    if constraints.get("no_files") and constraints.get("formats"):
        out.append({"code": "conflicting_files", "severity": "note",
                    "text": f"The request says no files but also names formats ({', '.join(constraints['formats'])}).",
                    "suggestion": "Produce the named formats (the more specific instruction) and mention it."})
    tops = re.findall(r"\btop\s+(\d{1,4})\b", low)
    if len(set(tops)) > 1:
        out.append({"code": "conflicting_top_n", "severity": "note", "text": f"Several top-N values are given ({', '.join(sorted(set(tops)))}).",
                    "suggestion": "Use the first one for the main result and mention the other."})
    if len(constraints.get("chart_types") or []) > 1 and (constraints.get("counts") or {}).get("charts") == 1:
        out.append({"code": "conflicting_chart", "severity": "note", "text": f"One chart was asked for but several types are named ({', '.join(constraints['chart_types'])}).",
                    "suggestion": "Pick the type that fits the data, say why."})
    # 7. document task with no documents at all
    if doc_task and not docs_this_message and not all_docs and not mentions_attachment and not is_answer:
        out.append({"code": "no_documents_for_document_task", "severity": "note",
                    "text": "This looks like a document-based task (mapping review / change impact / ETL build) but no documents are attached.",
                    "suggestion": "Work from the database only and say which parts need the documents."})
    return out


def tables_elsewhere(names: List[str], target: Any) -> List[Dict[str, Any]]:
    """Named tables that are missing here but present in another target's cached catalog (no DB round trips)."""
    from . import catalog
    found: List[Dict[str, Any]] = []
    if not names:
        return found
    cfg = get_config()
    for code in cfg.enabled_codes():
        if code == target.code:
            continue
        env, dbn = code.split("/")
        try:
            other = cfg.target(env, dbn)
            cat = json.loads(catalog._path(other).read_text(encoding="utf-8"))
        except (ConfigError, OSError, ValueError):
            continue
        have = {f"{t['schema']}.{t['table']}".lower() for t in cat.get("tables", [])}
        bare = {t["table"].lower(): f"{t['schema']}.{t['table']}".lower() for t in cat.get("tables", [])}
        for n in names:
            nl = n.lower()
            hit = nl if nl in have else bare.get(nl.split(".")[-1])
            if hit:
                found.append({"name": n, "target": code, "as": hit})
    return found[:10]


def render(items: List[Dict[str, Any]]) -> str:
    """Brief lines for Claude."""
    if not items:
        return ""
    lines = ["Discrepancies noticed by the intake (state them plainly in the answer under 'Discrepancies'; continue unless told otherwise):"]
    for it in items:
        lines.append(f"- [{it['severity']}] {it['text']}" + (f" → {it['suggestion']}" if it.get("suggestion") else ""))
    return "\n".join(lines)


def stop_message(items: List[Dict[str, Any]]) -> str:
    """Assistant text for a hard stop (no Claude run)."""
    stops = [it for it in items if it["severity"] == "stop"]
    notes = [it for it in items if it["severity"] != "stop"]
    lines = ["Before I start, one thing needs your decision:" if len(stops) == 1 else "Before I start, a few things need your decision:", ""]
    for it in stops:
        lines.append(f"- {it['text']}")
    if notes:
        lines.append("")
        lines.append("Also noted:")
        for it in notes:
            lines.append(f"- {it['text']}")
    lines.append("")
    lines.append("Pick an option above the message box (or type a reply) and I will continue. Nothing was run and nothing was charged for this check.")
    return "\n".join(lines)
