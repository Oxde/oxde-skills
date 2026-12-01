#!/usr/bin/env python3
"""Sender-policy gate for Trenchvis's mail lane.

Plain code, not a prompt, decides which mail the agent may read:

  always  sender or domain Mark approved        -> the agent may read the body and draft a reply
  never   sender or domain Mark blocked         -> invisible to the agent, never asked about
  bulk    automated senders (no-reply, alerts)  -> skipped silently unless Mark allows them
  ask     everyone else                         -> one Telegram question per sender, answered once

`read` refuses any message whose sender is not `always` (or approved once for that message), so
a body can only reach the model after Mark said yes. Nothing here sends, deletes or marks mail.

State lives in ~/.hermes/state/mail-gate/ (policy.json, items.json). Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
from email.utils import getaddresses
from typing import Any

HOME = pathlib.Path(os.environ.get("MAIL_GATE_HOME") or pathlib.Path.home() / ".hermes" / "state" / "mail-gate")
POLICY = HOME / "policy.json"
ITEMS = HOME / "items.json"
DRAFTS = HOME / "drafts"
MAX_ASKS_PER_SCAN = 3
MAX_ATTEMPTS = 3
BODY_LIMIT = 12000
FIELD, RECORD = "\x1f", "\x1e"
BULK_LOCAL = re.compile(r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|jobalerts?|notifications?|news(letter)?|subscribe|mailer|updates?|marketing|promo|digest)\b", re.I)
DEFAULT_POLICY: dict[str, Any] = {"always": [], "never": [], "once": {}, "version": 1}

LIST_SCRIPT = r'''
on clean(t)
 set AppleScript's text item delimiters to {ASCII character 30, ASCII character 31}
 set parts to text items of (t as text)
 set AppleScript's text item delimiters to " "
 set cleaned to parts as text
 set AppleScript's text item delimiters to ""
 return cleaned
end clean

set fieldSep to ASCII character 31
set recordSep to ASCII character 30
set outputRecords to {}
tell application "Mail"
 set box to mailbox "INBOX" of account "iCloud"
 set n to count of messages of box
 if n > 50 then set n to 50
 repeat with i from 1 to n
  set m to message i of box
  set end of outputRecords to ((id of m) as text) & fieldSep & ((date received of m) as text) & fieldSep & my clean(sender of m) & fieldSep & my clean(subject of m)
 end repeat
end tell
set AppleScript's text item delimiters to recordSep
return outputRecords as text
'''

# One field of one message, asked for by id. No delimiters, so mail text cannot forge another record.
FIELD_SCRIPT = r'''
on run argv
 set wanted to (item 1 of argv) as integer
 set which to item 2 of argv
 tell application "Mail"
  set m to first message of (mailbox "INBOX" of account "iCloud") whose id is wanted
  if which is "sender" then return (sender of m) as text
  if which is "subject" then return (subject of m) as text
  if which is "date" then return (date received of m) as text
 end tell
 error "unknown field " & which
end run
'''

READ_SCRIPT = r'''
on run argv
 set wanted to (item 1 of argv) as integer
 tell application "Mail"
  set box to mailbox "INBOX" of account "iCloud"
  set m to first message of box whose id is wanted
  set wasRead to read status of m
  set bodyText to content of m
  if (read status of m) is not wasRead then set read status of m to wasRead
  return bodyText
 end tell
end run
'''

DRAFT_SCRIPT = r'''
on run argv
 set toAddress to item 1 of argv
 set subjectText to item 2 of argv
 set bodyText to item 3 of argv
 tell application "Mail"
  set newMessage to make new outgoing message with properties {subject:subjectText, content:bodyText, visible:false}
  tell newMessage to make new to recipient at end of to recipients with properties {address:toAddress}
  save newMessage
 end tell
 return "saved"
end run
'''


# ---- pure logic (unit tested) ---------------------------------------------------------


def address_of(sender: str) -> str:
    """The one real address in a From value, or "" when it is ambiguous.

    Fails closed: a display name that itself carries an address ("boss@inholland.nl" <evil@x.com>)
    or any value with more than one address returns "", which classify() maps to `never`.
    """
    if sender.count("@") != 1 or sender.count("<") > 1 or sender.count(">") > 1:
        return ""
    addresses = [a for _, a in getaddresses([sender]) if a and "@" in a]
    if len(addresses) != 1:
        return ""
    address = addresses[0].strip().lower()
    return address if re.fullmatch(r"[^\s<>\"',;]+@[a-z0-9.-]+\.[a-z]{2,}", address) else ""


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1] if "@" in address else ""


def _matches(address: str, entries: list[str]) -> bool:
    """An entry is a full address, a domain, or a parent domain (inholland.nl covers student.inholland.nl)."""
    domain = domain_of(address)
    for raw in entries:
        entry = raw.strip().lower().lstrip("@")
        if not entry:
            continue
        if "@" in entry:
            if address == entry:
                return True
        elif domain == entry or domain.endswith("." + entry):
            return True
    return False


def classify(sender: str, policy: dict[str, Any], message_id: str | None = None) -> str:
    address = address_of(sender)
    if not address:
        return "never"  # an unparseable sender is never read and never asked about
    if _matches(address, policy.get("never", [])):
        return "never"
    if _matches(address, policy.get("always", [])):
        return "always"
    if message_id and policy.get("once", {}).get(str(message_id)) == "read":
        return "always"
    if is_bulk(address):
        return "bulk"
    return "ask"


BULK_ANYWHERE = re.compile(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|newsletter|jobalerts?|notification|marketing|mailer", re.I)
BULK_SUBDOMAIN = {"email", "e", "em", "send", "mail", "mailer", "news", "newsletter", "updates", "update", "marketing", "notifications", "info", "bounce", "reply"}


def is_bulk(address: str) -> bool:
    """Automated senders: skipped silently, never asked about. Mark can still `allow` one."""
    local, _, domain = address.partition("@")
    if BULK_LOCAL.match(local) or BULK_ANYWHERE.search(local):
        return True
    labels = domain.split(".")
    return len(labels) >= 3 and any(label in BULK_SUBDOMAIN for label in labels[:-2])


def code_for(address: str) -> str:
    return hashlib.sha1(address.encode("utf-8")).hexdigest()[:4].upper()


def plan(rows: list[dict[str, str]], policy: dict[str, Any], items: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Decide what the agent should see this scan. Mutates `items` (attempt counters, ask records)."""
    work: list[dict[str, Any]] = []
    asks: list[dict[str, Any]] = []
    stuck: list[dict[str, Any]] = []
    handled = items.setdefault("messages", {})
    asked = items.setdefault("asked", {})
    for row in rows:
        mid = str(row["id"])
        record = handled.get(mid)
        if record and record.get("state") in ("done", "skipped", "stuck_reported"):
            continue
        tier = classify(row["sender"], policy, mid)
        address = address_of(row["sender"])
        if tier == "always":
            record = handled.setdefault(mid, {"state": "pending", "attempts": 0, "sender": row["sender"], "subject": row["subject"]})
            record["attempts"] += 1
            if record["attempts"] > MAX_ATTEMPTS:
                record["state"] = "stuck_reported"
                stuck.append({"id": mid, "sender": row["sender"], "subject": row["subject"]})
            else:
                work.append({"id": mid, "sender": row["sender"], "subject": row["subject"], "date": row.get("date", ""), "attempt": record["attempts"]})
        elif tier == "ask":
            code = code_for(address)
            entry = asked.get(code)
            if entry is None and len(asks) < MAX_ASKS_PER_SCAN:
                asked[code] = {"address": address, "message_id": mid, "state": "asking", "attempts": 0}
                entry = asked[code]
            if entry and entry.get("state") == "asking" and entry.get("message_id") == mid:
                entry["attempts"] = entry.get("attempts", 0) + 1
                if entry["attempts"] <= MAX_ATTEMPTS:
                    asks.append({"code": code, "sender": row["sender"], "subject": row["subject"], "attempt": entry["attempts"]})
                else:
                    entry["state"] = "asked"  # the question could not be delivered three times; stop retrying
        # never and bulk: nothing is emitted, so nothing about them reaches the model
    return {"work": work, "asks": asks, "stuck": stuck}


def render(result: dict[str, list[dict[str, Any]]]) -> str:
    if not (result["work"] or result["asks"] or result["stuck"]):
        return "Mail gate: nothing to do."
    lines = ["Mail gate"]
    if result["work"]:
        lines += ["", "READ AND HANDLE (Mark approved these senders):"]
        lines += [f"- id {w['id']} · {w['sender']} · {w['subject']} · attempt {w['attempt']}" for w in result["work"]]
    if result["asks"]:
        lines += ["", "ASK MARK ONCE (you may not read these; subject and sender only):"]
        lines += [f"- code {a['code']} · {a['sender']} · {a['subject']} · attempt {a['attempt']}" for a in result["asks"]]
    if result["stuck"]:
        lines += ["", "STUCK (three attempts failed; tell Mark once, then stop):"]
        lines += [f"- id {s['id']} · {s['sender']} · {s['subject']}" for s in result["stuck"]]
    return "\n".join(lines)


def apply_answer(policy: dict[str, Any], items: dict[str, Any], code: str, answer: str) -> str:
    entry = items.get("asked", {}).get(code.upper())
    if entry is None:
        raise KeyError(f"unknown code {code!r}; run `mail_gate.py pending` to list open questions")
    address, mid = entry["address"], str(entry["message_id"])
    if answer == "always":
        if address not in policy["always"]:
            policy["always"].append(address)
        policy["never"] = [e for e in policy["never"] if e != address]
    elif answer == "never":
        if address not in policy["never"]:
            policy["never"].append(address)
        policy["always"] = [e for e in policy["always"] if e != address]
    elif answer == "read":
        policy.setdefault("once", {})[mid] = "read"
    elif answer == "skip":
        items.setdefault("messages", {})[mid] = {"state": "skipped", "attempts": 0, "sender": address, "subject": ""}
    else:
        raise ValueError(f"answer must be read, skip, always or never, not {answer!r}")
    entry["state"] = "answered:" + answer
    return address


# ---- state and Apple Mail -------------------------------------------------------------


def _load(path: pathlib.Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return json.loads(json.dumps(default))
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def parse_rows(text: str) -> list[dict[str, str]]:
    """Parse the Mail listing. Fails closed on anything a sender could have shaped."""
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for record in text.split(RECORD) if text else []:
        fields = record.split(FIELD)
        if len(fields) != 4 or not fields[0].isdigit():
            raise ValueError(f"malformed Mail record with {len(fields)} fields; nothing changed")
        if fields[0] in seen:
            raise ValueError(f"Mail listing has message id {fields[0]} twice; nothing changed")
        seen.add(fields[0])
        sender, subject = (re.sub(r"[\x00-\x1f\x7f]", " ", f) for f in fields[2:])
        rows.append({"id": fields[0], "date": fields[1], "sender": sender, "subject": subject})
    return rows


def _osascript(script: str, *args: str, timeout: int = 120) -> str:
    p = subprocess.run(["/usr/bin/osascript", "-e", script, *args], capture_output=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"Apple Mail call failed (exit {p.returncode}): {p.stderr.decode('utf-8', 'replace')[:300]}")
    return p.stdout.decode("utf-8").removesuffix("\n")


def fetch_rows() -> list[dict[str, str]]:
    return parse_rows(_osascript(LIST_SCRIPT))


def _message(mid: str) -> dict[str, str]:
    """Sender, subject and date of one message, each fetched directly by id.

    Access decisions use this, never the list output: the list is a delimiter-joined
    blob that contains text written by the sender.
    """
    if not str(mid).isdigit():
        raise ValueError(f"message id must be a number, got {mid!r}")
    return {"id": str(mid), **{k: _osascript(FIELD_SCRIPT, str(mid), k) for k in ("sender", "subject", "date")}}


# ---- commands ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mail_gate.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan", help="print what the agent should handle now (monitor output)")
    r = sub.add_parser("read", help="print one message body; refused unless the sender is approved")
    r.add_argument("id")
    d = sub.add_parser("draft", help="save a reply as a Mail draft (never sends)")
    d.add_argument("id"); d.add_argument("--body-file", required=True)
    f = sub.add_parser("done", help="mark a message handled")
    f.add_argument("id"); f.add_argument("--result", default="")
    a = sub.add_parser("answer", help="record Mark's answer to an ask: read | skip | always | never")
    a.add_argument("code"); a.add_argument("answer", choices=["read", "skip", "always", "never"])
    for name in ("allow", "block"):
        x = sub.add_parser(name, help=f"{name} a sender address or domain")
        x.add_argument("entry")
    sub.add_parser("asked", help="mark the open questions as delivered").add_argument("codes", nargs="+")
    b = sub.add_parser("baseline", help="mark every current inbox message handled except the newest N (run once at install)")
    b.add_argument("--keep", type=int, default=0)
    sub.add_parser("pending", help="list open questions and pending work")
    sub.add_parser("policy", help="print the policy")
    args = parser.parse_args(argv)
    policy = _load(POLICY, DEFAULT_POLICY)
    items = _load(ITEMS, {"messages": {}, "asked": {}})
    try:
        if args.cmd == "scan":
            result = plan(fetch_rows(), policy, items)
            _save(ITEMS, items)
            print(render(result))
        elif args.cmd == "read":
            row = _message(args.id)
            tier = classify(row["sender"], policy, args.id)
            if tier != "always":
                print(f"mail_gate: refused. Sender tier is {tier!r}; Mark has not approved reading this message.", file=sys.stderr)
                return 3
            body = _osascript(READ_SCRIPT, str(args.id))
            print(f"From: {row['sender']}\nSubject: {row['subject']}\nDate: {row['date']}\n\n{body[:BODY_LIMIT]}")
        elif args.cmd == "draft":
            row = _message(args.id)
            if classify(row["sender"], policy, args.id) != "always":
                print("mail_gate: refused. Drafts are only for approved senders.", file=sys.stderr)
                return 3
            body = pathlib.Path(args.body_file).read_text(encoding="utf-8")
            subject = row["subject"] if row["subject"].lower().startswith("re:") else "Re: " + row["subject"]
            DRAFTS.mkdir(parents=True, exist_ok=True)
            copy = DRAFTS / f"{args.id}-{dt.datetime.now().strftime('%Y%m%d-%H%M')}.txt"
            copy.write_text(f"To: {address_of(row['sender'])}\nSubject: {subject}\n\n{body}", encoding="utf-8")
            _osascript(DRAFT_SCRIPT, address_of(row["sender"]), subject, body)
            print(f"draft saved in Mail Drafts (not sent); copy at {copy}")
        elif args.cmd == "done":
            items.setdefault("messages", {}).setdefault(str(args.id), {"attempts": 0})
            items["messages"][str(args.id)].update({"state": "done", "result": args.result, "done_at": dt.datetime.now().isoformat(timespec="seconds")})
            _save(ITEMS, items)
            print(f"{args.id} -> done")
        elif args.cmd == "answer":
            address = apply_answer(policy, items, args.code, args.answer)
            _save(POLICY, policy); _save(ITEMS, items)
            print(f"{address}: {args.answer}")
        elif args.cmd in ("allow", "block"):
            target, other = ("always", "never") if args.cmd == "allow" else ("never", "always")
            entry = args.entry.strip().lower()
            if entry not in policy[target]:
                policy[target].append(entry)
            policy[other] = [e for e in policy[other] if e != entry]
            _save(POLICY, policy)
            print(f"{entry} -> {target}")
        elif args.cmd == "asked":
            for code in args.codes:
                entry = items.get("asked", {}).get(code.upper())
                if entry and entry.get("state") == "asking":
                    entry["state"] = "asked"
            _save(ITEMS, items)
            print("marked asked:", " ".join(c.upper() for c in args.codes))
        elif args.cmd == "baseline":
            rows = fetch_rows()  # Mail returns newest first
            for row in rows[args.keep:]:
                items.setdefault("messages", {}).setdefault(str(row["id"]), {"state": "skipped", "attempts": 0, "sender": row["sender"], "subject": row["subject"], "result": "baseline"})
            _save(ITEMS, items)
            print(f"baseline: {max(0, len(rows) - args.keep)} older messages marked handled, newest {min(args.keep, len(rows))} left for the gate")
        elif args.cmd == "pending":
            for code, entry in items.get("asked", {}).items():
                if entry.get("state") in ("asking", "asked"):
                    print(f"question {code}: {entry['address']} ({entry['state']})")
            for mid, rec in items.get("messages", {}).items():
                if rec.get("state") == "pending":
                    print(f"work {mid}: {rec.get('sender')} · {rec.get('subject')} · attempts {rec.get('attempts')}")
        elif args.cmd == "policy":
            print(json.dumps({k: policy.get(k) for k in ("always", "never")}, indent=1, ensure_ascii=False))
    except (KeyError, ValueError, RuntimeError) as exc:
        print(f"mail_gate: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
