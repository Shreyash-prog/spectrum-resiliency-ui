"""
Headless Chromium rendering (optional). Used for:
  * chart images that look exactly like the interactive chart (ECharts in a page, screenshot)
  * Mermaid diagrams as PNG (for PDF / Excel)
  * HTML -> PDF with full CSS (print_html_pdf), used by the HTML report renderer

Browser discovery, in order: settings.chromium_path, the Playwright-bundled Chromium, common system
paths (/usr/bin/chromium-browser, /usr/bin/chromium, /usr/bin/google-chrome). If nothing works the
module reports unavailable and the callers fall back to matplotlib / plain code blocks.

Pages are rendered from a data: URL with JavaScript enabled but no network access
(route interception blocks every request), so Claude-authored HTML cannot call out.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from .config import get_config

log = logging.getLogger("daa.browser")

_lock = threading.Lock()
_state: Dict[str, Any] = {"checked": False, "path": None, "reason": "", "profile": None, "args": None, "headless": True}
# Launch-flag profiles tried in order at detection time. Servers without a GPU / with a locked-down kernel differ in
# what makes Chromium's compositor produce a frame: --disable-gpu alone hangs Page.screenshot on some builds (new
# headless), software GL via SwiftShader fixes most of those, the old headless mode or single-process the rest.
PROFILES = [
    ("default", True, ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"]),
    ("swiftshader", True, ["--no-sandbox", "--disable-dev-shm-usage", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--in-process-gpu", "--disable-gpu-compositing"]),
    ("single-process", True, ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--single-process", "--no-zygote"]),
    ("old-headless", False, ["--headless=old", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--hide-scrollbars", "--mute-audio"]),
]
PROBE_HTML = "<html><body style='width:40px;height:40px;background:#fff'><div style='width:20px;height:20px;background:#0076BC'></div></body></html>"
from ._paths import STATIC, static_path
_CANDIDATES = ("/usr/bin/chromium-browser", "/usr/bin/chromium", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
               "/opt/google/chrome/chrome", "/usr/lib64/chromium-browser/chromium-browser")


def _vendor(name: str) -> str:
    return static_path("vendor", name).read_text(encoding="utf-8")


def _detect() -> Optional[str]:
    s = get_config().settings
    if not getattr(s, "use_chromium", True):
        _state["reason"] = "use_chromium is false in settings"
        return None
    if s.chromium_path:
        if os.path.exists(s.chromium_path):
            return s.chromium_path
        _state["reason"] = f"chromium_path {s.chromium_path} does not exist"
        return None
    for c in _CANDIDATES:
        if os.path.exists(c):
            return c
    for exe in ("chromium-browser", "chromium", "google-chrome"):
        p = shutil.which(exe)
        if p:
            return p
    return ""          # "" = let Playwright use its bundled browser if it has one


def available() -> bool:
    with _lock:
        if _state["checked"]:
            return _state["path"] is not None
        _state["checked"] = True
        path = _detect()
        if path is None:
            _state["path"] = None
            return False
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError:
            _state["reason"] = "playwright is not installed"; _state["path"] = None
            return False
        ok = False
        for name, headless, args, err in probe_profiles(path, timeout_ms=20000):
            if err is None:
                _state.update({"profile": name, "args": args, "headless": headless})
                ok = True
                break
            _state["reason"] = f"Chromium failed ({name}): {err[:160]}"
        _state["path"] = path if ok else None
        if ok:
            log.info("Headless Chromium available (%s, profile %s)", path or "playwright bundled", _state["profile"])
        else:
            _state["reason"] += " -- run scripts/check_browser.py for the per-profile diagnosis"
            log.warning("Headless Chromium not available: %s", _state["reason"])
        return ok


def profiles_to_try():
    """settings.chromium_args (when set) first and alone-with-fallbacks, then the built-in profiles."""
    s = get_config().settings
    custom = [a for a in (getattr(s, "chromium_args", "") or "").split() if a]
    out = []
    if custom:
        out.append(("settings.chromium_args", "--headless=old" not in custom, custom))
    return out + PROFILES


def probe_profiles(path: Optional[str], timeout_ms: int = 20000):
    """Yield (name, headless, args, error-or-None) for each launch profile until one renders the probe page."""
    for name, headless, args in profiles_to_try():
        try:
            png = _run(lambda page: page.screenshot(type="png"), PROBE_HTML, 40, 40, path, timeout_ms, args=args, headless=headless)
            yield name, headless, args, (None if png else "empty screenshot")
            if png:
                return
        except Exception as exc:  # noqa: BLE001
            yield name, headless, args, f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}"


def status() -> Dict[str, Any]:
    ok = available()
    return {"available": ok, "path": _state["path"] or ("playwright bundled" if ok else None), "reason": _state["reason"], "profile": _state.get("profile")}


def _run(fn, html: str, width: int, height: int, path: Optional[str] = None, timeout_ms: int = 30000, args: Optional[list] = None, headless: Optional[bool] = None):
    """Run fn(page) against a fresh headless browser page. Always on a dedicated thread: Playwright's sync API
    refuses to run on a thread that owns an asyncio loop (the MCP server and FastAPI both do)."""
    result: Dict[str, Any] = {}

    def work() -> None:
        try:
            result["value"] = _run_here(fn, html, width, height, path, timeout_ms, args, headless)
        except BaseException as exc:  # noqa: BLE001
            result["error"] = exc
    t = threading.Thread(target=work, name="daa-browser", daemon=True)
    t.start()
    t.join(timeout_ms / 1000 + 60)
    if t.is_alive():
        raise TimeoutError("browser rendering did not finish in time")
    if "error" in result:
        raise result["error"]
    return result["value"]


def _run_here(fn, html: str, width: int, height: int, path: Optional[str], timeout_ms: int, args: Optional[list] = None, headless: Optional[bool] = None):
    from playwright.sync_api import sync_playwright
    exe = _state["path"] if path is None else path
    launch_args = list(args if args is not None else (_state.get("args") or PROFILES[0][2]))
    is_headless = headless if headless is not None else bool(_state.get("headless", True))
    # a writable HOME / cache for the browser even when the service user's home is read-only
    scratch = Path(os.environ.get("TMPDIR") or "/tmp") / "daa-browser"
    try:
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        scratch = Path("/tmp")
    env = {**os.environ, "HOME": os.environ.get("HOME") or str(scratch), "XDG_CACHE_HOME": str(scratch / "cache"), "XDG_CONFIG_HOME": str(scratch / "config"),
           "FONTCONFIG_CACHE": str(scratch / "fontconfig")}
    with sync_playwright() as p:
        kwargs: Dict[str, Any] = {"headless": is_headless, "args": launch_args, "env": env, "timeout": min(timeout_ms, 30000)}
        if exe:
            kwargs["executable_path"] = exe
        browser = p.chromium.launch(**kwargs)
        try:
            ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2, java_script_enabled=True, offline=True)
            ctx.route("**/*", lambda route: route.abort())           # no network at all
            page = ctx.new_page()
            page.set_default_timeout(timeout_ms)
            page.set_content(html, wait_until="load")
            return fn(page)
        finally:
            browser.close()


# --------------------------------------------------------------------------- #
# Renderers
# --------------------------------------------------------------------------- #

def chart_png(spec: Dict[str, Any], width: int = 960, height: int = 520) -> bytes:
    """Screenshot of the ECharts rendering of a validated spec (animation off, 2x pixel ratio)."""
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:#fff}}#c{{width:{width}px;height:{height}px}}</style>
<script>{_vendor('echarts.min.js')}</script><script>{(STATIC / 'echarts-spec.js').read_text(encoding='utf-8')}</script></head>
<body><div id="c"></div><script>
var spec = {json.dumps(spec)}; var opt = window.daaChartOption(spec); opt.animation = false; opt.toolbox = undefined;
var ch = echarts.init(document.getElementById('c'), null, {{renderer: 'canvas'}}); ch.setOption(opt); window.__done = true;
</script></body></html>"""

    def shoot(page):
        page.wait_for_function("window.__done === true")
        page.wait_for_timeout(150)
        return page.locator("#c").screenshot(type="png")
    return _run(shoot, html, width, height)


def chart_svg(spec: Dict[str, Any], width: int = 960, height: int = 520) -> bytes:
    """ECharts SVG renderer output of a validated spec (vector, editable)."""
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:#fff}}#c{{width:{width}px;height:{height}px}}</style>
<script>{_vendor('echarts.min.js')}</script><script>{(STATIC / 'echarts-spec.js').read_text(encoding='utf-8')}</script></head>
<body><div id="c"></div><script>
var spec = {json.dumps(spec)}; var opt = window.daaChartOption(spec); opt.animation = false; opt.toolbox = undefined;
var ch = echarts.init(document.getElementById('c'), null, {{renderer: 'svg'}}); ch.setOption(opt); window.__done = true;
</script></body></html>"""

    def grab(page):
        page.wait_for_function("window.__done === true")
        page.wait_for_timeout(100)
        svg = page.evaluate("document.querySelector('#c svg').outerHTML")
        if not svg.startswith("<svg"):
            raise RuntimeError("no SVG produced")
        if 'xmlns="http://www.w3.org/2000/svg"' not in svg[:200]:
            svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
        return ('<?xml version="1.0" encoding="UTF-8"?>\n' + svg).encode("utf-8")
    return _run(grab, html, width, height)


def mermaid_png(code: str, width: int = 1000) -> bytes:
    """Render Mermaid text (flowchart, erDiagram, sequenceDiagram, gantt, ...) to PNG."""
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:#fff;font-family:Segoe UI,Helvetica,Arial,sans-serif}}#d{{display:inline-block;padding:12px}}</style>
<script>{_vendor('mermaid.min.js')}</script></head><body><div id="d" class="mermaid"></div>
<script>
mermaid.initialize({{startOnLoad:false, securityLevel:'strict', theme:'base', themeVariables:{{primaryColor:'#E8F1F9', primaryBorderColor:'#0076BC', primaryTextColor:'#16233A', lineColor:'#5B6B82', fontFamily:'Segoe UI, Helvetica, Arial'}}}});
mermaid.render('g', {json.dumps(code)}).then(function(r){{ document.getElementById('d').innerHTML = r.svg; window.__done = true; }}).catch(function(e){{ window.__err = String(e); }});
</script></body></html>"""

    def shoot(page):
        page.wait_for_function("window.__done === true || window.__err")
        err = page.evaluate("window.__err || null")
        if err:
            raise RuntimeError(f"Mermaid could not render the diagram: {err[:300]}")
        page.wait_for_timeout(100)
        return page.locator("#d").screenshot(type="png")
    return _run(shoot, html, width, 800)


def print_html_pdf(html: str, landscape: bool = False) -> bytes:
    """Full-CSS PDF of an HTML document (A4, print media, backgrounds on)."""
    def pdf(page):
        page.wait_for_timeout(300)
        page.emulate_media(media="print")
        return page.pdf(format="A4", landscape=landscape, print_background=True,
                        margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"})
    return _run(pdf, html, 1100, 1400, timeout_ms=90000)


def html_png(html: str, width: int = 1200, height: int = 800) -> bytes:
    return _run(lambda page: page.screenshot(type="png", full_page=True), html, width, height)


def svg_png(svg: bytes, width: int = 1600) -> bytes:
    """Rasterise an SVG document (logo, chart export) to a transparent PNG at the given width."""
    import base64
    data_url = "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii")
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>html,body{{margin:0;background:transparent}}img{{display:block;width:{width}px;height:auto}}</style></head>
<body><img id="i" src="{data_url}" onload="window.__done=true" onerror="window.__err='svg did not load'"></body></html>"""

    def shoot(page):
        page.wait_for_function("window.__done === true || window.__err")
        err = page.evaluate("window.__err || null")
        if err:
            raise RuntimeError(err)
        return page.locator("#i").screenshot(type="png", omit_background=True)
    return _run(shoot, html, width, 1200)
