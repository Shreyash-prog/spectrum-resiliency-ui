"""Build the self-contained demo tour (one HTML file, screenshots embedded).

    python scripts/demo/build_tour.py <shots-dir> <out.html>
"""
import base64
import html
import json
import sys
from pathlib import Path

STEPS = [
    ("01-login", "Sign in", "Spectrum-branded sign-in. Sessions last six hours, then people sign in again.",
     ["Corporate email and Studio password - email-only sign-in is switched off", "The animation shows the product's job: rows leave Oracle, pass the DQ shield and land on S3"]),
    ("02-dashboard", "Dashboard", "Every config in the selected environment at a glance.",
     ["The environment switcher (top right) changes only your own session", "The session clock warns ten minutes before sign-out"]),
    ("03-list", "Config list", "Ten per page with quick navigation and multi-select filters.",
     ["Health chips show lint errors and warnings", "Tick rows to get SQL, compare, bulk update, clone or delete them together"]),
    ("04-new", "Smart new config", "Type the target table and the rest fills itself from team conventions.",
     ["The banner shows how complete the config is, with a moving percentage", "Fields marked Auto were derived; type over one to pin your own value"]),
    ("05-dq", "Existing DQ SQL, parsed", "Production DQ SQL is read back into individual checks and rebuilt without loss.",
     ["Each CASE check becomes a typed rule; anything unusual is kept as custom SQL", "Hide the preview panel to give the rules table full width"]),
    ("06-testrun", "Test run", "See what the job would do before it exists - mock run plus optional read-only database checks.",
     ["Every step of the framework, with simulated volumes, file names and error codes", "Every check has a plain-English reason; errors block saving and INSERT scripts"]),
    ("07-pipeline", "Pipeline builder", "Draft EH loads and Ora2S3 exports together and see the flow.",
     ["Table, EH load, warehouse table, export and S3 destinations, linked automatically", "Dots move in the direction data flows; insert everything in one transaction"]),
    ("08-compare", "Compare room", "Two or three configs side by side.",
     ["Amber cells differ from the base config; the bar shows how similar each one is", "Edit any cell or copy a value across, then save with optimistic locking"]),
    ("09-multi", "Multi-create", "Many configs of one framework at once, validated together.",
     ["S3 drafts start from the most common pattern; the GPG recipient is learned from existing configs", "Names that already exist are caught before anything is written"]),
    ("10-sql", "SQL studio", "Downloadable INSERT, UPDATE, MERGE or DELETE scripts, editable first.",
     ["CONFIG_JSON over 4,000 characters is chunked into 3,999-character TO_CLOB pieces", "Configs with errors lock INSERT, UPDATE and MERGE until they are fixed"]),
    ("11-dq-trending", "DQ trending", "Seven industry methods to spot rises and falls in rejected rows.",
     ["Robust z-score, rolling sigma, IQR, EWMA, day-of-week, percent change and SPC rules", "Red with an up arrow is worse, green with a down arrow is better; the legend says so"]),
    ("12-dq-found", "What the method found", "Every flagged day comes with its reasoning and a suggested next step.",
     ["The strongest finding is explained in plain words", "Click a flagged day to open its sample rows"]),
    ("13-load", "Load trending", "Rows loaded per day against a cleaned baseline.",
     ["Drops are red (missing data), spikes are amber (duplicates or replays)", "The open period is shown but never scored"]),
    ("14-ai", "AI data reliability", "One standard, versioned Glean prompt producing structured tests and discrepancies.",
     ["View exactly what Glean receives", "Results come back as a colourful report with reasoning for every test"]),
    ("15-audit", "Usage overview", "Usage measured from what people actually do, not just sign-ins.",
     ["Active now, active today, weekly active people, active hours, writes and failure rate", "Written insights explain what changed and why it matters"]),
    ("16-people", "People", "Each person's last activity, time spent, sessions and top feature.",
     ["Click a person to see their sessions and timeline"]),
    ("17-trail", "Audit trail", "Every change with who, when and exactly what changed.",
     ["Filter by person, category, action, environment, outcome and date", "Expand a row for the diff; export to CSV"]),
    ("18-registry", "Field registry and scanner", "The UI follows the framework code without a release.",
     ["A daily scan adds new keys and retires removed ones", "Admins can relabel fields or move them between essentials and Advanced"]),
    ("19-help", "Help on every page", "The sidebar Help button (or the ? key) explains the current page and its colours.",
     []),
    ("20-dark", "Dark mode", "Every page works in light and dark.", []),
]

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resiliency Studio tour</title>
<style>
:root{--bg:#F3F6FA;--panel:#FFFFFF;--ink:#0F1B2D;--ink2:#46556B;--ink3:#7A889C;--line:#DCE3EC;--brand:#0073D1;--brand2:#1A8BEA;--navy:#0B1F3A}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0A1424;--panel:#101D31;--ink:#E8EEF6;--ink2:#B3C0D1;--ink3:#7F8FA6;--line:#22324A}}
:root[data-theme="dark"]{--bg:#0A1424;--panel:#101D31;--ink:#E8EEF6;--ink2:#B3C0D1;--ink3:#7F8FA6;--line:#22324A}
*{box-sizing:border-box}html,body{margin:0;height:100%}
body{background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;display:grid;grid-template-columns:300px 1fr;min-height:100vh}
aside{background:var(--navy);color:#fff;padding:24px 16px;overflow-y:auto;position:sticky;top:0;height:100vh}
.brand{display:flex;gap:10px;align-items:center;margin:0 8px 22px}
.brand b{font-size:17px;letter-spacing:-.02em;display:block}.brand small{color:rgb(255 255 255/.55);font-size:12px}
.arcs path{animation:sig 3.6s ease-in-out infinite}.arcs path:nth-child(2){animation-delay:.35s}
@keyframes sig{0%,100%{opacity:.2}35%{opacity:1}60%{opacity:.45}}
ol{list-style:none;margin:0;padding:0;counter-reset:s}
li button{all:unset;box-sizing:border-box;display:flex;gap:10px;width:100%;padding:8px 10px;border-radius:9px;cursor:pointer;color:rgb(255 255 255/.72);font-size:14px}
li button:hover{background:rgb(255 255 255/.06);color:#fff}
li button[aria-current="step"]{background:rgb(26 139 234/.18);color:#fff;box-shadow:inset 3px 0 0 var(--brand2)}
li button span.n{font-variant-numeric:tabular-nums;color:rgb(255 255 255/.4);min-width:20px}
li button:focus-visible{outline:2px solid var(--brand2)}
main{padding:28px 36px 40px;min-width:0}
.top{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.top h1{font-size:26px;margin:0;letter-spacing:-.02em}
.top .meta{color:var(--ink3);font-size:13px}
.ctrls{margin-left:auto;display:flex;gap:8px}
.btn{border:1px solid var(--line);background:var(--panel);color:var(--ink);padding:8px 14px;border-radius:10px;font:600 14px system-ui;cursor:pointer}
.btn.primary{background:var(--brand);border-color:var(--brand);color:#fff}
.btn:focus-visible{outline:2px solid var(--brand2);outline-offset:2px}
.progress{height:4px;background:var(--line);border-radius:4px;overflow:hidden;margin-bottom:18px}
.progress i{display:block;height:100%;background:linear-gradient(90deg,var(--brand),#14B8A6);transition:width .35s cubic-bezier(.2,.8,.2,1)}
.frame{background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:0 10px 30px -12px rgb(15 23 42/.25)}
.chrome{display:flex;gap:6px;align-items:center;padding:9px 12px;border-bottom:1px solid var(--line)}
.chrome i{width:10px;height:10px;border-radius:50%;background:var(--line)}
.chrome span{margin-left:10px;font:12px ui-monospace,monospace;color:var(--ink3)}
.frame img{display:block;width:100%;height:auto;animation:in .35s cubic-bezier(.2,.8,.2,1)}
@keyframes in{from{opacity:.3;transform:translateY(6px)}to{opacity:1;transform:none}}
.cap{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:24px;margin-top:18px}
.cap p{margin:0;font-size:16px;color:var(--ink2);max-width:62ch}
.cap ul{margin:0;padding-left:18px;color:var(--ink2)}.cap li{margin:4px 0}
@media (max-width:900px){body{grid-template-columns:1fr}aside{position:static;height:auto}.cap{grid-template-columns:1fr}main{padding:20px 16px}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
</style>
</head>
<body>
<aside>
  <div class="brand">
    <svg viewBox="0 0 32 32" width="34" height="34" aria-hidden="true"><rect width="32" height="32" rx="8" fill="rgb(255 255 255 / .08)"/><path d="M9.5 9 19.5 16 9.5 23z" fill="#1A8BEA"/><g class="arcs" fill="none" stroke="#38A0F0" stroke-width="1.8" stroke-linecap="round"><path d="M22 13.2a4 4 0 0 1 0 5.6"/><path d="M24.6 10.6a7.6 7.6 0 0 1 0 10.8"/></g></svg>
    <div><b>Spectrum</b><small>Resiliency Studio - guided tour</small></div>
  </div>
  <ol id="nav"></ol>
</aside>
<main>
  <div class="top">
    <h1 id="title"></h1><span class="meta" id="meta"></span>
    <div class="ctrls">
      <button class="btn" id="prev" aria-label="Previous screen">Previous</button>
      <button class="btn" id="play" aria-pressed="false">Play tour</button>
      <button class="btn primary" id="next" aria-label="Next screen">Next</button>
    </div>
  </div>
  <div class="progress" aria-hidden="true"><i id="bar"></i></div>
  <div class="frame"><div class="chrome"><i></i><i></i><i></i><span id="url"></span></div><img id="img" alt=""></div>
  <div class="cap"><p id="lead"></p><ul id="notes"></ul></div>
</main>
<script>
const STEPS = __STEPS__;
let i = 0, timer = null;
const $ = (id) => document.getElementById(id);
const nav = $('nav');
STEPS.forEach((s, n) => {
  const li = document.createElement('li'); const b = document.createElement('button');
  b.innerHTML = '<span class="n">' + (n + 1) + '</span><span></span>'; b.lastChild.textContent = s.title;
  b.onclick = () => { stop(); show(n); }; li.appendChild(b); nav.appendChild(li);
});
function show(n) {
  i = (n + STEPS.length) % STEPS.length; const s = STEPS[i];
  $('title').textContent = s.title; $('meta').textContent = (i + 1) + ' of ' + STEPS.length;
  const img = $('img'); img.src = s.img; img.alt = s.title + ' screen'; img.style.animation = 'none'; void img.offsetWidth; img.style.animation = '';
  $('url').textContent = s.url; $('lead').textContent = s.lead;
  const ul = $('notes'); ul.innerHTML = ''; s.notes.forEach((t) => { const li = document.createElement('li'); li.textContent = t; ul.appendChild(li); });
  $('bar').style.width = ((i + 1) / STEPS.length * 100) + '%';
  [...nav.querySelectorAll('button')].forEach((b, k) => { if (k === i) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current'); });
}
function stop() { clearInterval(timer); timer = null; $('play').textContent = 'Play tour'; $('play').setAttribute('aria-pressed', 'false'); }
$('prev').onclick = () => { stop(); show(i - 1); };
$('next').onclick = () => { stop(); show(i + 1); };
$('play').onclick = () => { if (timer) return stop(); timer = setInterval(() => show(i + 1), 6000); $('play').textContent = 'Pause'; $('play').setAttribute('aria-pressed', 'true'); };
document.addEventListener('keydown', (e) => { if (e.key === 'ArrowRight') { stop(); show(i + 1); } if (e.key === 'ArrowLeft') { stop(); show(i - 1); } if (e.key === ' ') { e.preventDefault(); $('play').click(); } });
show(0);
</script>
</body>
</html>
"""

URLS = {"01": "/login", "02": "/dashboard", "03": "/configs/eh", "04": "/configs/eh/new", "05": "/configs/eh/edit", "06": "/configs/eh/edit · Test run",
        "07": "/studio/pipeline", "08": "/studio/compare", "09": "/studio/multi-create", "10": "/studio/sql", "11": "/dq/trending", "12": "/dq/trending",
        "13": "/dq/load", "14": "/ai/reliability", "15": "/admin/audit", "16": "/admin/audit?tab=people", "17": "/admin/audit?tab=trail",
        "18": "/admin/registry", "19": "/studio/pipeline · Help", "20": "/dq/trending · dark"}


def main(shots: str, out: str) -> None:
    steps = []
    for key, title, lead, notes in STEPS:
        p = Path(shots) / f"{key}.jpg"
        if not p.exists():
            print("missing", p)
            continue
        steps.append({"title": title, "lead": lead, "notes": notes, "url": "resiliency-studio" + URLS[key[:2]],
                      "img": "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()})
    Path(out).write_text(TEMPLATE.replace("__STEPS__", json.dumps(steps)), encoding="utf-8")
    print(f"wrote {out} with {len(steps)} screens ({Path(out).stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
