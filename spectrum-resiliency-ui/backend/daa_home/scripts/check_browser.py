"""
Headless Chromium diagnosis: which binary, which version, which launch profile renders a screenshot, and whether
Chromium itself (without Playwright) can take one. Run as the service user:

    .venv/bin/python scripts/check_browser.py            # tries every profile, prints timings and errors
    .venv/bin/python scripts/check_browser.py --raw      # also runs chromium --headless --screenshot directly

When a profile works, the app picks it automatically at start-up; to pin it, copy its flags into
settings.yaml -> chromium_args.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _bootstrap import ROOT  # noqa: E402,F401  (puts the app on sys.path)
from daa import browser  # noqa: E402
from daa.config import get_config  # noqa: E402

OK, BAD = "  [ok] ", "  [FAIL] "


def main() -> int:
    s = get_config().settings
    print(f"use_chromium: {s.use_chromium}; chromium_path: {s.chromium_path or '(auto)'}; chromium_args: {getattr(s, 'chromium_args', '') or '(none)'}")
    path = browser._detect()
    if path is None:
        print(BAD + browser._state["reason"]); return 1
    exe = path or "(playwright bundled chromium)"
    print(f"binary: {exe}")
    if path:
        try:
            ver = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
            print(f"version: {(ver.stdout or ver.stderr).strip()[:120]}")
        except Exception as exc:  # noqa: BLE001
            print(BAD + f"--version failed: {exc}")
    try:
        import playwright
        print(f"playwright: {getattr(playwright, '__version__', '?')}")
    except ImportError:
        print(BAD + "playwright not installed (pip install -r requirements.txt)"); return 1
    print("\nLaunch profiles (first success wins; the app repeats this at start-up):")
    winner = None
    for name, headless, args, err in browser.probe_profiles(path, timeout_ms=20000):
        t0 = time.monotonic()
        if err is None:
            print(OK + f"{name:22} headless={headless} {' '.join(args)}")
            winner = (name, args)
            break
        print(BAD + f"{name:22} {err}")
    if "--raw" in sys.argv and path:
        print("\nChromium alone (no Playwright): --headless --screenshot about:blank")
        out = os.path.join(tempfile.gettempdir(), "daa_probe.png")
        for flags in (["--headless", "--no-sandbox", "--disable-gpu"], ["--headless=old", "--no-sandbox", "--disable-gpu"], ["--headless", "--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]):
            try:
                t0 = time.monotonic()
                r = subprocess.run([path] + flags + ["--disable-dev-shm-usage", f"--screenshot={out}", "--window-size=200,200", "about:blank"], capture_output=True, text=True, timeout=60)
                size = os.path.getsize(out) if os.path.exists(out) else 0
                print((OK if size else BAD) + f"{' '.join(flags):70} -> {size} bytes in {time.monotonic() - t0:.1f}s" + ("" if size else f"; stderr: {(r.stderr or '').strip().splitlines()[-1:][0][:160] if r.stderr.strip() else 'none'}"))
                if os.path.exists(out):
                    os.remove(out)
            except Exception as exc:  # noqa: BLE001
                print(BAD + f"{' '.join(flags):70} -> {type(exc).__name__}: {str(exc)[:120]}")
    print()
    if winner:
        print(f"RESULT: Chromium renders with profile '{winner[0]}'. Nothing to configure; to pin it set in settings.yaml:\n  chromium_args: \"{' '.join(winner[1])}\"")
        return 0
    print("RESULT: no profile rendered a screenshot. Typical causes on RHEL: the EPEL chromium package is missing its "
          "font/GL libraries (dnf install -y chromium mesa-libGL mesa-libEGL mesa-dri-drivers liberation-fonts), /tmp is mounted noexec, or a "
          "security module blocks the renderer (check journalctl / audit.log). Until fixed the app uses matplotlib charts and skips screenshots.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
