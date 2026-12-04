# Skills as markdown files

A skill is a small markdown file that gives the Analyst your own rules and steps for a kind of question. Add one on the **Skills** page
(**Upload a skill (.md)** or **Write a skill**), then run it in the Analyst by typing `/its-name`, for example `/weekly-load-check table=CHARTER.ACCOUNT`.
The Analyst also lists your skills to itself, so it can pick one when a question matches.

## The format

A front matter block, then the body.

```markdown
---
name: Weekly load check
description: Check last week's loads for a table and list anything late.
inputs: table:table, days:number=7
---
## Rules
- Only read data; never suggest a write.
- Say which date column you used.

## Steps
1. Find the load times of {{table}} over the last {{days}} days.
2. List the days with no load and how late the others were.
```

| Part | Required | Meaning |
|---|---|---|
| `name:` | yes | 2 to 120 characters. The command is the name in lowercase with dashes (`weekly-load-check`). |
| `description:` | yes | One line saying what the skill is for. The Analyst reads it to decide when to use the skill. |
| `inputs:` | no | Comma-separated `name[:type][=default]`. Types: `text` (default), `number`, `month`, `date`, `table`, `window`. An input with a default is optional. |
| `triggers:` | no | Comma-separated phrases that start the skill when your message begins with one. |
| `## Rules` | no | A bullet list, up to 12. Rules the Analyst must keep on every run. |
| `## Steps` | yes | A numbered or bulleted list, 1 to 8 steps, done in order. Write `{{input}}` where an input's value goes; every `{{name}}` must be declared under `inputs:`. |

Without a `## Steps` heading, the list in the body is read as the steps.

## Limits and checks

- At most **20 KB** per file; plain text only.
- The file is refused if it looks like it contains a secret: a password or key assignment, a bearer token, an AWS key, a private key, or a connection string
  with a password. Use an input that the person fills in at run time instead.
- A skill holds instructions, not SQL to run. The Analyst's own read-only guard still decides what it may read, so a skill cannot widen access.
- Up to 100 skills each. Skills are kept per environment (a skill added in DEV is not listed in QA).

## Who sees a skill

New skills are **private** (only you). Choose **My team** to share one; teammates can run it but only you can edit or delete it.
Deleting a skill removes it from every list and from `/name`.

## API

All under `/api/v1/copilot/skills/mine`, signed-in users only.

| Call | Does |
|---|---|
| `GET /` | Your skills and your team's. |
| `POST /` with `{"markdown": "...", "scope": "private" or "team"}` | Add a skill. A refused file returns 422 with a plain sentence. |
| `GET /{id}` | One of your skills, with its markdown. |
| `PUT /{id}` with `{"markdown": "...", "scope": "..."}` | Edit it (either field). |
| `DELETE /{id}` | Delete it. |

## Example

A second example, with a choice of month and no inputs beyond that:

```markdown
---
name: Month-end volume check
description: Compare a table's row counts for a month with the month before and flag swings over 20 percent.
inputs: table:table, month:month=last month
---
## Rules
- Report counts per day, not only totals.
- Name any day where the count moved more than 20 percent from the same weekday last week.

## Steps
1. Count rows per day in {{table}} for {{month}} and for the month before.
2. Flag the days that moved more than 20 percent and say what else changed those days.
3. Finish with one sentence a manager could repeat.
```
