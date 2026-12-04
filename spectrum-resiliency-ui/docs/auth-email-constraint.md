# The accounts table refuses Spectrum emails (ORA-02290)

**Status: needs a DBA. The application never runs this change.**

## What happens

On the real server, a new person asking for access with a Spectrum email gets "The data service is unavailable right now". The server log shows:

```
POST /api/v1/auth/signup -> CRASH :: IntegrityError: ORA-02290: check constraint (CHARTER.APP_USERS_EMAIL_CHK) violated
```

`CHARTER.APP_USERS` has a check constraint on the email column (almost certainly "must end in @cox.com"). Everything that writes a Spectrum email into that table is refused by it:

| Action | Statement | Result today |
|---|---|---|
| A new person requests access | `INSERT` into `CHARTER.APP_USERS` | ORA-02290 |
| An administrator approves a request that was queued in Spectrum | `INSERT` (active account) | ORA-02290 |
| A Cox user moves to their Spectrum email | `UPDATE ... SET email = <spectrum email>` | ORA-02290 |

## What Spectrum does while the constraint is unchanged (no database change needed)

- A new request is **kept in Spectrum's own store** (`so_access_requests`) and appears under Admin > Users > Pending marked "queued locally", so it still reaches an administrator. The person sees "Registration submitted".
- Approving a queued request needs the constraint changed, so the administrator sees the precise reason (not "unavailable") and the request stays pending.
- The Cox ID move shows the same reason before anything is changed. The Cox ID keeps working, the ticket is not used up, and nothing is half moved.
- `bin/so doctor <email>` prints the constraint text, whether `user@cox.com`, `user@spectrum.com` and `user@charter.com` satisfy it, and the draft below.

## Read-only: look at the constraint

```sql
SELECT constraint_name, status, validated, search_condition_vc
  FROM all_constraints
 WHERE owner = 'CHARTER' AND table_name = 'APP_USERS' AND constraint_type = 'C';
```

(`search_condition_vc` needs Oracle 12c or later; on older versions select `search_condition`.)

## DRAFT change for a DBA to review and run in DEV first

**NOT run by the application.** Adjust the pattern to the domains you want (the application's `SO_SPECTRUM_DOMAINS` default is `spectrum.com,charter.com`; Cox accounts are still accepted until everyone has moved).

The new rule is **added under a new name and validated first, and only then is the old one dropped**, so the table is never left without an email check: if the ADD fails (a row would break it), nothing has changed.

```sql
ALTER TABLE CHARTER.APP_USERS ADD CONSTRAINT APP_USERS_EMAIL_CHK2
  CHECK (REGEXP_LIKE(LOWER(email), '^[a-z0-9._%+-]+@(cox|spectrum|charter)\.com$')) ENABLE VALIDATE;

ALTER TABLE CHARTER.APP_USERS DROP CONSTRAINT APP_USERS_EMAIL_CHK;
```

Notes for the review:

- This keeps the original rule's shape (lower-cased, a restricted local part, anchored at both ends) and only widens the domain list. If the original constraint checked other things (length, an `@` and a dot), copy those parts into the new condition: read the original text with the query above first, and save it.
- `ENABLE VALIDATE` checks every existing row; existing `@cox.com` rows satisfy the new condition. If it fails, a row has an email outside the three domains: list them with
  `SELECT email FROM CHARTER.APP_USERS WHERE NOT REGEXP_LIKE(LOWER(email), '^[a-z0-9._%+-]+@(cox|spectrum|charter)\.com$');`
- The application stores emails in lower case.
- After the second statement the only email rule is `APP_USERS_EMAIL_CHK2`; `bin/so doctor` lists check constraints by name, so it does not matter that the name changed.

### Rollback

```sql
ALTER TABLE CHARTER.APP_USERS ADD CONSTRAINT APP_USERS_EMAIL_CHK
  CHECK ( <the original condition text you saved from the query above> ) ENABLE VALIDATE;
ALTER TABLE CHARTER.APP_USERS DROP CONSTRAINT APP_USERS_EMAIL_CHK2;
```

If any Spectrum emails were stored after the change, the original condition will refuse to validate (the ADD fails and nothing changes): move those rows back or add it `ENABLE NOVALIDATE` knowingly.

## After the change

1. Run `bin/so doctor <your email>`: the three sample addresses should now say "accepted".
2. Approve the requests that are waiting under Admin > Users > Pending ("queued locally"): approval creates the accounts.
3. Cox users sign in with their Cox ID once and complete the move.


## Second refusal after the constraint was widened: ORA-02292 (child record found)

Once `APP_USERS_EMAIL_CHK` accepts Spectrum emails, the Cox ID move reaches the next step and used to fail with:

```
ORA-02292: integrity constraint (CHARTER.<FK name>) violated - child record found
```

`APP_USERS.email` is the key that other tables point at by foreign key (password resets, the audit log, possibly more). Oracle has no `ON UPDATE CASCADE`, so `UPDATE CHARTER.APP_USERS SET email = <new>` is refused while any child row exists. No database change is needed: the application now renames the account without changing the key in place, in one transaction:

1. `INSERT` a copy of the account row under the new email (password hash replaced; must-change-password `N`; failed logins reset; lockout cleared). Every other column, including the role and the environment roles, is copied as it is.
2. `UPDATE <child table> SET <email column> = <new> WHERE LOWER(<email column>) = LOWER(<old>)` for each child table.
3. `DELETE` the old account row (it has no children left).
4. `COMMIT`; any error rolls the whole thing back and the Cox ID keeps working.

The child tables are not hard-coded: they are read from the data dictionary (`ALL_CONSTRAINTS`, `ALL_CONS_COLUMNS`, `ALL_TAB_COLS`; read-only) the first time a move runs and cached for the life of the process. Only the simple layout is handled. The move stops, before touching a row, and names the table when:

- a child's foreign key has more than one column,
- the account table has another unique key besides the email (a copied row would collide), or
- the dictionary returns a name that is not a plain identifier.

`bin/so doctor <email>` prints the result of the same discovery, for example:

```
OK   move dry run: CHARTER.APP_PASSWORD_RESETS.EMAIL  (constraint FK_..., on delete NO ACTION, enabled)
OK   move dry run: the move will re-point 2 child tables and then remove the old row
```

or `BLOCKED: <reason>`. Send that output if the move still fails: the real foreign-key layout of the shared accounts database is only known once the doctor has run there.


## What the move does not prove, and what to do about it (review finding F6)

The Cox ID -> Spectrum move asks for the Spectrum address and a new password, and **nothing is ever emailed**, so the application cannot prove that the person owns the address they typed. Someone with a Cox ID could claim a Spectrum address that belongs to a colleague (and would keep their own role). What the application does about it:

- **Every move is visible and can be undone.** Admin > Users > **Recent moves** lists who moved to which address, when, from which network address, and whether the Spectrum data followed. **Undo** puts the account back on the Cox ID, with its data. A `MOVE_UNVERIFIED_EMAIL` audit event is written for every move.
- **Optional approval.** With `SO_MOVE_REQUIRES_APPROVAL=1` nothing moves until an administrator approves it in Recent moves (the person keeps signing in with the Cox ID meanwhile, and is told so). Default: off.
- An address that already has an account, a move request or a queued access request cannot be claimed by a move.

Residual risk with approval off: a wrong claim is only found when someone looks. Turn approval on for the first weeks if that matters.

## Other settings added with this review

| Setting | Default | What it does |
|---|---|---|
| `SO_MIGRATE_OTHER_DOMAINS` | `0` | `1` also moves accounts on domains that are neither Cox nor Spectrum (default: only `SO_MIGRATE_FROM_DOMAINS` move, so break-glass or service accounts are left alone) |
| `SO_MOVE_REQUIRES_APPROVAL` | off | an administrator approves each move |
| `SO_MOVE_REWRITE_AUDIT` | off | `1` rewrites the old email in `CHARTER.APP_AUDIT_LOG` during the move. Off by default: it alters history, scans a big table inside the move, and can fail on a missing or immutable table. The move writes `ACCOUNT_MIGRATED` (new email) and `ACCOUNT_MOVED_TO` (old email) rows instead |
| `SO_MOVE_PLAN_RETRY_SEC` | `300` | a cached "the layout blocks the move" answer is read again after this many seconds, so a DBA fix needs no restart |
| `SO_RATE_LIMIT`, `SO_RATE_LIMIT_SCALE` | on, 1 | per-address and per-email limits on sign-in, sign-up, the move and the strength meter (`off` disables; `2` doubles every limit) |
| `SO_ACCESS_QUEUE_MAX` | `500` | cap on access requests queued locally; an address turned down in the last 24 hours cannot queue again |

## When the Spectrum half of a move fails

The accounts database (Oracle) and Spectrum's own store (SQLite) cannot share a transaction. The move is written down in `so_move_pending` before Oracle commits, the Cox ID points to the new email as soon as Oracle has the new account, and the Spectrum data (chats, reports, saved queries, budgets, Jira and Claude tokens, usage history, the Data Analysis Agent account) is moved in one SQLite transaction. If that second half fails the person is still signed in, `bin/so doctor` shows "N move(s) whose Spectrum data has not followed yet", and it is finished automatically at their next request or by `bin/so move-repair <old-email>` (run it with no argument to list them). What moves is found from the live schema (every TEXT column called owner, actor, email, `*_email`, `*_by`, `by`), not from a list, so a new table is covered when it is created.
