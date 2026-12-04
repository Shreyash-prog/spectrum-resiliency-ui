# Schemas a connection may read: explicit lists, and `"*"` for a service account

Every connection in `config/databases.yaml` says which schemas Spectrum may read through it (`available_schemas`). Everything that reads data (the Analyst and the agent tools, SQL analysis, S2TM, Verity, Data compare, the pickers) uses that one answer. A schema that is not on it is refused with `Schema X is not allowed in PROD/SBEDW. Allowed: ...`.

## Why `"*"`

A SERVICE ACCOUNT (for example PROD/SBEDW signing in as `CCAP`) can read many schemas. Listing them by hand is slow and goes stale, and the account's own name is not the only schema it reads. A connection can say that every schema the account can read is in scope.

## What `"*"` means

```yaml
SBEDW:
  user: "CCAP"
  available_schemas: ["*"]        # every schema this account can read
  exclude_schemas: ["HR_PRIVATE"] # optional: leave these out
```

- The list is worked out **from the data dictionary, read-only**: the distinct owners of `ALL_TABLES`, `ALL_VIEWS` and `ALL_MVIEWS`, i.e. what the account is actually granted. Nothing is inferred from names.
- **Excluded:** schemas Oracle maintains (`ALL_USERS.ORACLE_MAINTAINED = 'N'` on 12c and later; on older versions a built-in list: SYS, SYSTEM, XDB, MDSYS, CTXSYS, ORDSYS, OUTLN, DBSNMP, APPQOSSYS, AUDSYS, GSMADMIN_INTERNAL, LBACSYS, OJVMSYS, WMSYS, DVSYS, OLAPSYS, ORDDATA, ORDPLUGINS, SI_INFORMTN_SCHEMA, SYSMAN, EXFSYS, ANONYMOUS, DIP, XS$NULL, REMOTE_SCHEDULER_AGENT, SYSBACKUP, SYSDG, SYSKM, SYSRAC, GGSYS, DBSFWUSER, and `APEX_*`, `FLOWS_*`, `SPATIAL_*`), anything in `exclude_schemas`, and names that are not plain identifiers.
- Names written beside the star (`["*", "EXTRA"]`) are kept even if the account cannot list them.
- The account's own schema is the default for unqualified table names when it is on the list, else the first schema.
- It is **opt-in per connection** and works on any connection of any environment (DEV, QA, PROD). Nothing is converted automatically.
- **Metadata connections** (`is_metadata: true`; they hold `CHARTER.INFA_PROCESS_METADATA_CFG`, or the accounts) ignore the star unless you also set `wildcard_ok: true` on that connection. `bin/so doctor` says "wildcard ignored on a metadata connection; set wildcard_ok: true on it to allow".

## What does not change

Every schema found this way goes through the same checks as an explicit one: the SELECT-only guard, row caps, timeouts, the audit, the block on Spectrum's own tables, and identifiers checked before they reach SQL. The Oracle grants of the account are still the real limit: Spectrum cannot read what the account cannot.

## Cache and failure

- Resolved on first use (not at start-up), cached for `SO_SCHEMA_CACHE_SEC` seconds (default 900). A failed lookup is remembered for `SO_SCHEMA_FAIL_CACHE_SEC` (default 60) so a broken database is not hit on every call. The dictionary query has a short timeout (`SO_SCHEMA_QUERY_SEC`, default 8).
- **It fails closed.** If the dictionary cannot be read, the connection is limited to the explicit names beside the star, or to the account's own schema, and the picker, the connection test and `bin/so doctor` say `schemas could not be listed: ORA-xxxxx`. It never opens everything.
- Very wide accounts: the start-of-question catalog and schema overview cover the account's own schema and the first `SO_WILDCARD_CATALOG_SCHEMAS` schemas (default 12); every schema found is still accepted by name.

## Privileged accounts

If the account holds `DBA`, `SELECT_CATALOG_ROLE`, `SELECT ANY TABLE` or `SELECT ANY DICTIONARY`, `"*"` would reach far more than a service account's own grants. The doctor and the Admin connections page warn. Use a read-only account that is granted only the schemas it should read, or list the schemas explicitly.

## Turn it on for a connection (copy and paste)

Back up first, then edit with `sed` (SBEDW in PROD as the example; change the names):

```bash
cd /export/home/infa/res/spectrum-resiliency-ui
cp config/databases.yaml config/databases.yaml.bak-$(date +%Y%m%d-%H%M)
sed -i '/^  PROD:/,$ { /^      SBEDW:/,/^      [A-Z_]*:/ { s/^\(        available_schemas:\).*$/\1 ["*"]/; /^          - /d } }' config/databases.yaml
bin/so stop && SO_HOST=0.0.0.0 SO_PORT=8100 SO_COOKIE_SECURE=0 bin/so start
bin/so doctor <your email> | sed -n '/5b/,/^$/p'
```

To leave some schemas out, add under the connection: `exclude_schemas: ["HR_PRIVATE"]`.

## Switch a connection back to an explicit list

```bash
sed -i '/^  PROD:/,$ { /^      SBEDW:/,/^      [A-Z_]*:/ s/^\(        available_schemas:\).*$/\1 ["CCAP", "CALL"]/ }' config/databases.yaml
```

then restart. Or restore the backup: `cp config/databases.yaml.bak-<stamp> config/databases.yaml`.

## Check

`bin/so doctor <email>`, section 5b, lists every connection of every environment in one table (explicit N schemas, wildcard -> M resolved, wildcard ignored), the first 40 resolved names of each wildcard connection, and any note or privileged-account warning. All of it is read-only.
