---
name: projects
description: Use before working on any of Mark's projects (university, internship, content, jobgent, visa, qufit), when a date, deadline, meeting or status changes, when Mark asks what is going on with a project, or when Taskclaw and the second brain seem to disagree. Gives the project's rules, state note, dated facts and open tasks in one call, and the write-back rule.
---

# Projects

Mark's work lives in three places that must stay one system:

- Taskclaw: what to do and when.
- The second brain (`~/Projects/2ndbrain`): what is known.
- You: you read both and write back to both.

The project list in the vault, `90-systems/projects.md`, ties them together. Tool:
`~/.hermes/hermes-agent/venv/bin/python ~/.hermes/bin/projects.py`

| Command | Gives |
|---|---|
| `projects.py list` | every project, its owner, Taskclaw area and state note |
| `projects.py show <key>` | one project: what you may do alone, what you must ask, the state note path, dated facts, open tasks |
| `projects.py check` | where Taskclaw and the vault disagree |

## Before you work on a project

1. `projects.py show <key>`.
2. Read the state note it names. Read deeper notes only if the task needs them.
3. Stay inside "may do alone". Anything under "must ask Mark first" waits for his yes.

## After anything changes: write back to both sides

A new date, a moved meeting, a finished step, an answer from someone:

1. Taskclaw: create or update the task (date, time, notes).
2. State note: add or change the line under `## Upcoming`, exactly
   `- YYYY-MM-DD [HH:MM] | what | task #N`, and set the header's `updated:` to today.
   Say in the text when a date is unconfirmed, and where it came from.
3. When a date has passed, move its line out of `## Upcoming` into the note's history as a
   normal dated sentence.

Never write a fact into the state note that you did not see in a source. Never claim an
approval, an offer or a sent message that is not confirmed.

## When `check` reports something

Fix what is yours without asking: a dated fact with no task (create the task and add its
number to the line), a past line still under Upcoming, a task number that moved. Tell Mark
only what needs him: an area name that does not exist in Taskclaw, a project with no state,
tasks that belong to no project. One short message, not one per line.
