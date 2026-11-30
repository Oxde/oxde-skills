---
name: mail-gate
description: Use when Mark answers a "May I read it?" mail question (read/skip/always/never plus a 4-character code), or asks which senders Trenchvis may read, or wants to allow or block a sender.
---

# mail-gate — who Trenchvis may read

A script, `~/.hermes/bin/mail_gate.py`, decides in code which mail you may read. Senders are
`always` (read and draft), `never` (invisible), bulk (skipped), or unknown (ask Mark once).
The `mail-desk` job asks Mark with a line ending in codes like `read A7F2 · always A7F2`.

Run it with `~/.hermes/hermes-agent/venv/bin/python ~/.hermes/bin/mail_gate.py <command>`.

## When Mark answers

- "read A7F2" → `answer A7F2 read` (this one message only)
- "skip A7F2" → `answer A7F2 skip`
- "always A7F2" → `answer A7F2 always` (this sender from now on)
- "never A7F2" → `answer A7F2 never` (never ask again, never read)

He may answer loosely ("yes read that one", "always for Laurianne"). Run `pending` to find the
code. After `read` or `always`, the next mail-desk run handles the message; tell him that in one
line. Confirm what you recorded, nothing more.

## When Mark talks about senders

- "you can read everything from Inholland" → `allow inholland.nl`
- "never touch my bank mail" → `block bunq.com`
- "who can you read?" → `policy`

A domain covers its subdomains. `never` always wins over `always`.

## Never

- Read a mail the gate refuses, or call Apple Mail directly to get around it.
- Send, reply, delete, archive or mark mail. Drafts only, through `mail_gate.py draft`.
- Change the policy without Mark saying so in this chat.
