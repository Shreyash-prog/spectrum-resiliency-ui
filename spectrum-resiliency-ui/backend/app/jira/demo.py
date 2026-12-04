"""A synthetic Jira for DEMO mode (no network). Every issue is invented and labelled as such; it mirrors the demo
warehouse's story so the Insight Agent can be shown end to end. It honours the same read-only surface."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List

from ..resiliency import warehouse as wh
from .client import KEY_RE, MAX_JQL, MAX_RESULTS, JiraDenied, JiraError


def _issues() -> List[Dict[str, Any]]:
    now = wh.now()
    ago = lambda h: (now - dt.timedelta(hours=h)).isoformat(timespec="seconds")   # noqa: E731
    I = lambda key, summary, status, prio, who, typ, c, u, labels, desc, comments=(), changes=(): {   # noqa: E731
        "key": key, "summary": summary, "status": status, "priority": prio, "assignee": who, "type": typ, "created": ago(c), "updated": ago(u),
        "labels": labels, "resolution": "Done" if status in ("Done", "Closed") else "", "description": desc,
        "comments": [{"author": a, "created": ago(h), "body": b} for a, h, b in comments],
        "changes": [{"at": ago(h), "by": a, "items": [it]} for a, h, it in changes]}
    return [
        I("DATA-412", "Contact Dictionary loaded 0 rows: partner CDC file is header-only", "In Progress", "Highest", "Dana Whitfield", "Incident", 3, 0.5,
          ["contact-dictionary", "partner-feed", "sev1"],
          "The 06:10 contact_cdc file from the CRM partner arrived on time but contains only the header row. The load completed with 0 rows; the outbound partner feed re-sent empty parts.",
          [("Dana Whitfield", 2.5, "Partner confirmed an export job failure on their side; they will re-send by 11:30 ET."), ("Sam Patel", 1.0, "Holding the outbound partner feed until the re-send lands.")],
          [("Dana Whitfield", 2.8, "status: To Do → In Progress")]),
        I("DATA-409", "Outbound Partner Feed delivered empty files (depends on Contact Dictionary)", "Blocked", "High", "Sam Patel", "Incident", 3, 1,
          ["partner-feed", "export"], "Downstream of DATA-412: two parts delivered with headers only and the done file written.",
          [("Sam Patel", 1.2, "Blocked until DATA-412 is resolved.")], [("Sam Patel", 1.2, "status: In Progress → Blocked")]),
        I("DATA-405", "Labor Extract to S3: part 8 missing, done file not written", "In Progress", "High", "Priya Natarajan", "Bug", 5, 2,
          ["labor-extract-s3", "s3"], "7 of 8 parts arrived; the job timed out writing part 8. Re-run window is 12:00 ET.",
          [("Priya Natarajan", 2.2, "Raised the writer timeout in the export config draft; awaiting the noon window.")]),
        I("DATA-398", "Work Order Fact late: ORA-01652 unable to extend temp segment in staging", "Open", "High", "Unassigned", "Bug", 7, 4,
          ["work-order-fact", "oracle"], "Upstream staging load failed with ORA-01652 at 05:42. Temp tablespace TEMP_STG at 98%.",
          [("Hiroshi Tanaka", 4.1, "DBA ticket raised to add a temp file to TEMP_STG.")]),
        I("DATA-391", "Video Viewership Daily volume down 38% vs 4-week median", "Open", "Medium", "Liam O'Connor", "Task", 20, 9,
          ["video-viewership", "volume"], "Anomaly engine flagged a drop on the last business date; suspected missing device feed.", ()),
        I("DATA-387", "Customer Accounts DQ rejects spike: CUST_TYPE_CD null from CRM_EAST", "In Review", "Medium", "Elena Rossi", "Bug", 30, 6,
          ["customer-accounts", "dq"], "Reject spike concentrated in one error code and one source system.",
          [("Elena Rossi", 6.5, "Fix proposed upstream; validation rule unchanged.")], [("Elena Rossi", 6.2, "status: In Progress → In Review")]),
        I("DATA-380", "Billing Revenue Daily missed its 08:30 window twice last week", "Done", "Medium", "Arjun Mehta", "Task", 160, 40,
          ["billing-revenue", "slo"], "Window extended after the upstream partner moved their export; SLO reviewed with finance.", (),
          [("Arjun Mehta", 40, "status: In Review → Done")]),
        I("DATA-376", "Mobile Activations: Pacific window not opened yet is reported as late in old dashboards", "Done", "Low", "Mei Chen", "Bug", 220, 100,
          ["mobile-activations"], "Old dashboards used ET; the status engine evaluates in the product's time zone.", ()),
        I("DATA-371", "Network Usage Hourly: add DST-aware deadline tests", "To Do", "Low", "Noah Fischer", "Task", 300, 120, ["network-usage", "tests"], "", ()),
        I("DATA-366", "Subscriber Monthly Snapshot: month-end calendar confirmation for Q4", "To Do", "Medium", "Grace Okafor", "Task", 400, 200,
          ["subscriber-monthly"], "Confirm month-end business calendar with finance for Q4.", ()),
    ]


def _match(issue: Dict[str, Any], jql: str) -> bool:
    j = jql.lower()
    for term in re.findall(r'(?:text|summary)\s*~\s*"([^"]+)"', jql, flags=re.I):
        hay = " ".join([issue["summary"], issue["description"], " ".join(issue["labels"])]).lower()
        if not all(w in hay for w in re.findall(r"[a-z0-9]+", term.lower())):
            return False
    m = re.search(r'key\s*=\s*"?([A-Z][A-Z0-9_]+-\d+)"?', jql, flags=re.I)
    if m and issue["key"] != m.group(1).upper():
        return False
    if re.search(r"statuscategory\s*!=\s*done|resolution\s+is\s+empty|resolution\s*=\s*unresolved", j) and issue["status"] in ("Done", "Closed"):
        return False
    m = re.search(r'status\s*=\s*"([^"]+)"', jql, flags=re.I)
    if m and issue["status"].lower() != m.group(1).lower():
        return False
    m = re.search(r'project\s*=\s*"?([A-Z0-9_]+)"?', jql, flags=re.I)
    if m and not issue["key"].startswith(m.group(1).upper() + "-"):
        return False
    return True


class DemoJira:
    label = "Jira (DEMO, synthetic issues)"

    def __init__(self, token: str) -> None:
        if len(token or "") < 8:
            raise JiraError("That token is too short.")

    def myself(self) -> Dict[str, Any]:
        return {"name": "Demo Jira user", "email": ""}

    def search(self, jql: str, max_results: int = 20, start_at: int = 0) -> Dict[str, Any]:
        jql = (jql or "").strip()
        if not jql or len(jql) > MAX_JQL:
            raise JiraDenied("JQL must be 1–1,000 characters.")
        hits = [i for i in _issues() if _match(i, jql)]
        hits.sort(key=lambda i: i["updated"], reverse=True)
        keep = ("key", "summary", "status", "priority", "assignee", "type", "updated", "created", "labels", "resolution")
        n = min(max_results, MAX_RESULTS)
        out = [{**{k: i[k] for k in keep}, "reporter": "Demo Reporter", "resolved": i["updated"] if i["resolution"] else "", "project": i["key"].split("-")[0],
                "components": [], "fix_versions": [], "parent": ""} for i in hits[max(0, start_at): max(0, start_at) + n]]
        return {"total": len(hits), "issues": out}

    def issue(self, key: str) -> Dict[str, Any]:
        if not KEY_RE.fullmatch(key):
            raise JiraDenied("Not a Jira issue key.")
        for i in _issues():
            if i["key"] == key:
                return dict(i)
        raise JiraError("Not found in Jira, or your account cannot see it.")
