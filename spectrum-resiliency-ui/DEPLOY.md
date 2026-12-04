# Deploying Spectrum Resiliency Studio 2.5.7 on dukebidc96

The bundle `cox-eh-studio-2.5.7.tar.gz` contains everything the server needs:
- the application, with the UI already built;
- its own Python 3.11;
- every Python library.

It needs no internet, no root and no system Python. The server's Python 3.6.8 is
left untouched. It runs on x86_64 Linux with glibc 2.17 or newer, which includes
RHEL/CentOS 7 and later.

There are two ways to install:

| | Folder | Ports | The current app |
|---|---|---|---|
| **Side by side** (for testing) | `/export/home/infa/cox-eh-studio` | 8100 backend, 8180 UI | keeps running, untouched |
| **Replace** (when you are ready) | `/export/home/infa/cox-eh` | 8000 backend, 8080 UI | stopped and kept as a backup |

## 1. Bring the old app back (only if 2.0 replaced it)

The 2.0 deploy moved your old app to `cox-eh.backup.20261023_152202`. Put it back:

```bash
bash /export/home/infa/cox-eh/deploy/rollback.sh
```

This stops 2.0 and moves it to `cox-eh.failed.<date_time>`. Then it moves the
backup back to `/export/home/infa/cox-eh` and starts it on its usual ports
(8000/8080).

Check that it is up:

```bash
bash /export/home/infa/cox-eh/bin/status.sh
```

Open `http://dukebidc96.<domain>:8080/` and confirm it is the old app.

2.0 has no Oracle migrations, so the old app reads the same tables as before.

## 2. Copy the bundle to the server

From your laptop:

```bash
scp cox-eh-studio-2.5.7.tar.gz cox-eh-studio-2.5.7.tar.gz.sha256 infa@dukebidc96:/export/home/infa/
```

On Windows you can use WinSCP instead. Copy both files into `/export/home/infa/`.

## 3. Install 2.5.7 next to the old app

```bash
cd /export/home/infa
sha256sum -c cox-eh-studio-2.5.7.tar.gz.sha256      # should print: OK
tar -xzf cox-eh-studio-2.5.7.tar.gz
bash cox-eh-studio-2.5.7/deploy/deploy-side-by-side.sh
```

The script:

1. **Checks the server:** CPU type, glibc, free space (600 MB) and that ports
   8100 and 8180 are free.
2. **Unpacks Python:** puts the bundled Python 3.11 in `/export/home/infa/.cox-eh-python/`.
3. **Installs:** puts 2.5.7 in `/export/home/infa/cox-eh-studio`.
4. **Copies the old app's data:** it only reads `/export/home/infa/cox-eh`, and
   never stops or changes it. It copies:
   - `.env`
   - `config/databases.yaml` (connections)
   - `config/save_target.yml`
   - `config/email_defaults.yaml`
   - `config/access_control.yaml` (users)
   - any other config file
   - `state/` and `logs/`
5. **Points the copy at itself:** writes ports 8100/8180 into the new `.env` and
   rewrites any path there that pointed at `/export/home/infa/cox-eh`.
6. **Creates its own virtualenv:** separate from the old app's.
7. **Starts and checks `/health`:** process IDs go in
   `cox-eh-studio/run/`, so its stop and start commands never touch the old app.

When it finishes:

```
UI      http://dukebidc96.<domain>:8180/
```

Both apps now run at the same time:

| App | UI |
|---|---|
| Old app | `http://dukebidc96.<domain>:8080/` |
| New Studio | `http://dukebidc96.<domain>:8180/` |

> **Both apps use the same Oracle database and the same users.** Anything you
> save, insert, update or delete in the new Studio changes the real data. Use the
> DEV environment while testing.

If ports 8100 or 8180 are already used on this server, choose others:

```bash
BACKEND_PORT=8200 UI_PORT=8280 bash cox-eh-studio-2.5.7/deploy/deploy-side-by-side.sh
```

### Everyday commands for the new Studio

```bash
bash /export/home/infa/cox-eh-studio/bin/status.sh
bash /export/home/infa/cox-eh-studio/bin/stop_all.sh
bash /export/home/infa/cox-eh-studio/bin/start_all.sh
tail -f /export/home/infa/cox-eh-studio/logs/backend.out
```

### A newer test build later

Unpack the newer bundle and run its `deploy/deploy-side-by-side.sh` again. The
script keeps the previous copy as `cox-eh-studio.backup.<date_time>`. From then on
it keeps the side-by-side copy's own settings and data. To undo that update:

```bash
bash /export/home/infa/cox-eh-studio/deploy/rollback.sh
```

### Remove the test copy

```bash
bash /export/home/infa/cox-eh-studio/bin/stop_all.sh
mv /export/home/infa/cox-eh-studio /export/home/infa/cox-eh-studio.removed
```

## 4. When testing is done: switch over

```bash
cd /export/home/infa
bash cox-eh-studio-2.5.7/deploy/deploy.sh                # replaces the old app on 8000/8080
bash /export/home/infa/cox-eh-studio/bin/stop_all.sh     # stop the test copy
```

`deploy.sh` stops the old app and moves it to `cox-eh.backup.<date_time>`. It
installs 2.5.7 in `/export/home/infa/cox-eh` with the old app's settings, users,
state and logs.

To go back to the old app at any time:

```bash
bash /export/home/infa/cox-eh/deploy/rollback.sh
```

## After the first start

1. Sign in with an existing Studio account. Passwords and roles live in the
   database, so they are unchanged.
2. Open **Users & access → Onboard legacy users**. People who only had email
   sign-in get a 72-hour activation link.
3. Optionally, point the scanner at the framework code in
   `config/app_config.yaml → studio.scanner.framework_sources`.

`UPGRADE.md` lists every setting and every new feature.

## Glean (AI assistant and QA agents)

1. Set your Glean address once in `config/app_config.yaml` (in the install folder),
   under `studio.glean_bridge.glean_url` (for example `https://cox.glean.com/`).
   Then stop and start the Studio.
2. Each person clicks the dot next to the session timer in the header and picks
   **Download glean-bridge.zip**. Then they load it in Chrome: open
   `chrome://extensions`, turn on Developer mode, click **Load unpacked** and pick
   the folder.
3. Their copy works only with this Studio's address and their own key. **New key**
   in the same drawer retires older copies.

`studio.glean_bridge.min_role` sets who may download the bridge (default VIEWER).
Running the QA agents' SQL still needs editor access in that environment.

## Verity Loop (AI Data reliability)

- Size limit: tables above `studio.verity.scan_limit_rows` (default 50 million)
  get a date window. The Studio asks for one, or picks the most recent days
  that fit under `window_budget_rows`. Both settings are in
  `config/app_config.yaml`.
- Predictions and reports use Python libraries (statsmodels, scikit-learn, scipy,
  matplotlib, reportlab, python-pptx, sqlglot). They are in the bundle and install
  offline. The bundle is larger because of them, about 170 MB.

## Can't sign in?

Run the sign-in check on the server. Use the folder you installed to:
`cox-eh-studio` for the side-by-side copy, `cox-eh` after switching.

```bash
bash /export/home/infa/cox-eh-studio/bin/auth_doctor.sh you@cox.com
```

It checks:
- the database login;
- the connection;
- the `CHARTER.APP_USERS` table;
- your account: whether it exists, is active, has a password and is locked out.

It names whatever is wrong. The most common cause is the Oracle password variable,
for example `ORA_DEV_PASSWORD`, missing for the new install. Add it to that
install's `.env`, then stop and start.

To set your own admin password directly on the server:

```bash
bash /export/home/infa/cox-eh-studio/bin/set_password.sh you@cox.com
# no account yet? create one:
bash /export/home/infa/cox-eh-studio/bin/set_password.sh you@cox.com --role admin
```

It asks for the password twice. Then it activates the account, clears any
lockout, and records the change in the sign-in events.

To move everyone from the old app, sign in as admin and open
**Users & access → Reset links**. Tick the people (or **Select all** / **Never
signed in**), choose how long the links last (1, 3 or 7 days) and click **Create
reset links**. Use **Copy all** or **CSV**, then send each person only their own
link. They open it, choose a password and sign in.

## If something goes wrong

- **"Port 8100 is still in use":** another process is using it. Pick other ports
  with `BACKEND_PORT=… UI_PORT=…`, as shown above. The script stops before changing
  anything.
- **Backend not healthy:** read `logs/backend.out` in the install folder. A wrong
  password or host in `config/databases.yaml` shows up there.
- **To change ports later:** edit `COX_EH_PORT` and `COX_EH_FRONTEND_PORT` in that
  install's `.env`, then stop and start it.
- **Never set `COX_EH_DEMO=1` on this server.** It replaces the database with sample
  data. The deploy script refuses to continue if it finds it in `.env`.
