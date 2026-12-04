"""Why can Kiro's Spectrum tools not reach Oracle? Reproduces it outside Kiro and prints the FULL error.

    cd backend && python -m app.tools.kiro_db_check <your-email> <ENV> [CONNECTION]
    e.g.         python -m app.tools.kiro_db_check me@charter.com DEV CHARTER_SB_DEDW

It builds the same tool-server environment Kiro gets (kiro_cli.build_tools), then tries `select ... from dual`
  A. in a child process that has ONLY that environment (what Kiro's tool server sees), and
  B. in a child process with the full web-server environment (what the app itself sees).
If A fails and B works, something the tool server is not given is missing (the report lists names only, never values).
If both fail, the problem is the connection itself (listener, service name, network, credentials); the message below says which.
Read-only: one SELECT from dual. No passwords are printed.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import textwrap

CHILD = textwrap.dedent("""
    import sys, traceback
    env, conn = sys.argv[1], (sys.argv[2] or None)
    try:
        from app import database
        with database.get_connection(env, conn) as c:
            cur = c.cursor()
            cur.execute("select 'CONNECTED', sys_context('USERENV','CURRENT_USER'), sys_context('USERENV','DB_NAME') from dual")
            print("RESULT:", cur.fetchone())
    except BaseException as e:
        print("FAILED:", type(e).__name__)
        n, seen = e, 0
        while n is not None and seen < 6:
            print("  ->", str(n).replace(chr(10), " | ")[:600])
            n = n.__cause__ or n.__context__
            seen += 1
        sys.exit(2)
""")


def _run(label: str, env: dict, backend: str, db_env: str, conn: str) -> None:
    print(f"\n=== {label} ===")
    try:
        r = subprocess.run([sys.executable, "-c", CHILD, db_env, conn or ""], env=env, cwd=backend, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        print("TIMED OUT after 60 s (a firewall dropping the connection looks like this)")
        return
    print((r.stdout or "").strip() or "(no output)")
    err = [ln for ln in (r.stderr or "").splitlines() if ln.strip()][-8:]
    if err:
        print("stderr (last lines):")
        for ln in err:
            print("   ", ln[:300])


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    email, db_env = sys.argv[1], sys.argv[2].upper()
    conn = sys.argv[3].upper() if len(sys.argv) > 3 else ""
    backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    root = os.path.dirname(backend)
    sys.path.insert(0, backend)
    # Set up the environment the way bin/start_backend.sh does: the .env file, and COX_EH_CONFIG_DIR = <app folder>/config.
    for envfile in (os.path.join(backend, ".env"), os.path.join(root, ".env")):
        if os.path.isfile(envfile):
            with open(envfile, encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    ln = ln.strip()
                    if not ln or ln.startswith("#") or "=" not in ln:
                        continue
                    k, v = ln.split("=", 1)
                    k, v = k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'")
                    if k and k.replace("_", "").isalnum() and k not in os.environ:
                        os.environ[k] = v
    if not os.environ.get("COX_EH_CONFIG_DIR"):
        for cand in (os.path.join(root, "config"), os.path.join(backend, "config")):
            if os.path.isfile(os.path.join(cand, "app_config.yaml")):
                os.environ["COX_EH_CONFIG_DIR"] = cand
                break
    print(f"Config folder: {os.environ.get('COX_EH_CONFIG_DIR') or '(default)'}")
    from app import database
    from app.copilot import kiro_cli

    name, cfg = database._resolve_connection(db_env, conn or None)
    pw_var = cfg.get("password_env")
    print(f"Connection used: {db_env}/{name}   user={cfg.get('user')}   mode={cfg.get('mode', 'thin')}   password variable={pw_var}")
    print(f"  host={cfg.get('host') or '(dsn)'} port={cfg.get('port', 1521)} service={cfg.get('service_name') or '(dsn)'}")
    print(f"  password variable set in THIS shell: {bool(pw_var and os.environ.get(pw_var))}")

    host, port = cfg.get("host"), int(cfg.get("port", 1521) or 1521)
    if host:
        try:
            socket.create_connection((host, port), timeout=8).close()
            print(f"  network: {host}:{port} is reachable")
        except OSError as exc:
            print(f"  network: CANNOT reach {host}:{port}  ({exc})")

    ctx = {"actor": email, "env": db_env, "connection": conn or None, "route": {}, "_events": None, "db_links": []}
    srv = kiro_cli.build_tools(ctx)["config"]["mcpServers"]["spectrum"]
    senv = dict(srv["env"])
    print("\nEnvironment Kiro's tool server gets (names only):")
    print("  password variables:", [k for k in senv if "PASS" in k.upper()] or "NONE  <-- the tool server has no database password")
    print("  Oracle client settings:", {k: bool(senv.get(k)) for k in ("TNS_ADMIN", "LD_LIBRARY_PATH", "ORACLE_HOME", "COX_EH_CONFIG_DIR", "PATH", "HOME")})
    print("  total variables:", len(senv))

    _run("A. only what Kiro's tool server gets", senv, backend, db_env, conn)
    _run("B. the full web-server environment", dict(os.environ), backend, db_env, conn)
    print("\nRead it like this: A fails, B works -> something is missing from the tool server's environment (see the lists above)."
          "\n                   both fail     -> the connection itself (the text after DPY-6005 says why: ORA-01017 = credentials, ORA-12541/12514 = listener or service, timeout = network).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
