#!/usr/bin/env python3
"""Fact sheet for Trenchvis's morning brief.

Plain code gathers what is true this morning, so the brief is written from facts and not from
memory: today's tasks, dated facts from the second brain's project state notes, deadlines in the
next week with where each one stands, what the mail and deadline desks did since the last brief,
and what is waiting on Mark. The agent only words it.

Prints the fact sheet to stdout (Hermes injects it into the job prompt). `--mark` records the
time of this brief, so the next one reports only what happened since. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import deadline_desk  # noqa: E402
import projects  # noqa: E402

STATE_ROOT = pathlib.Path(os.environ.get("TRENCHVIS_STATE") or pathlib.Path.home() / ".hermes" / "state")
BRIEF_STATE = STATE_ROOT / "morning-brief" / "state.json"
MAIL_ITEMS = STATE_ROOT / "mail-gate" / "items.json"
DESK_ITEMS = STATE_ROOT / "deadline-desk" / "items.json"
STALE_AFTER_DAYS = 2
MAX_TODAY = 8
MAX_MISMATCHES = 6
FACT_HORIZON_DAYS = 7


# ---- pure logic (unit tested) ---------------------------------------------------------

def _open(task: dict[str, Any]) -> bool:
    return task.get("status") not in deadline_desk.CLOSED and not task.get("completedAt")


def _date(value: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def today_tasks(tasks: list[dict[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    """Open tasks planned for today or due today, timed ones first."""
    picked = [t for t in tasks if _open(t) and (_date(t.get("whenDate")) == today or _date(t.get("deadline")) == today)]
    return sorted(picked, key=lambda t: (t.get("whenTime") or "99:99", int(t["id"])))


def tomorrow_timed(tasks: list[dict[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    nxt = today + dt.timedelta(days=1)
    return sorted([t for t in tasks if _open(t) and _date(t.get("whenDate")) == nxt and t.get("whenTime")], key=lambda t: t["whenTime"])


def stale_count(tasks: list[dict[str, Any]], today: dt.date) -> int:
    """Open tasks planned more than a couple of days ago and never closed."""
    return sum(1 for t in tasks if _open(t) and (d := _date(t.get("whenDate"))) is not None and (today - d).days > STALE_AFTER_DAYS)


def deadline_lines(tasks: list[dict[str, Any]], desk: dict[str, Any], today: dt.date) -> list[str]:
    lines = []
    for task in deadline_desk.eligible(tasks, today):
        left = (deadline_desk.due_date(task) - today).days
        when = "TODAY" if left == 0 else "tomorrow" if left == 1 else "yesterday (overdue)" if left < 0 else f"in {left} days"
        item = desk.get(str(task["id"]), {})
        state = item.get("state", "new")
        if state == "prepped":
            stand = f"prep ready: {item.get('note', '')} (folder {deadline_desk.pack_dir(task)})"
        elif state == "needs":
            stand = f"waiting on Mark: {item.get('note', '')}"
        elif state == "none":
            stand = "nothing to prepare"
        else:
            stand = "not assessed yet"
        lines.append(f"#{task['id']} {task['title']} | due {str(task['deadline'])[:10]} ({when}) | {stand}")
    return lines


def since(items: dict[str, Any], key: str, cutoff: str) -> list[tuple[str, dict[str, Any]]]:
    """Entries whose ISO timestamp under `key` is later than the cutoff."""
    return sorted(((k, v) for k, v in items.items() if str(v.get(key) or "") > cutoff), key=lambda kv: str(kv[1].get(key)))


def fact_lines(facts: list[projects.Fact], tasks: list[dict[str, Any]], today: dt.date) -> tuple[list[str], list[str]]:
    """Dated facts from the state notes: (today and tomorrow, rest of the week).

    A fact tied to a task that TODAY already lists is left out, so nothing is said twice.
    """
    shown = {int(t["id"]) for t in today_tasks(tasks, today)}
    near: list[str] = []
    later: list[str] = []
    for f in facts:
        left = (f.date - today).days
        if left < 0 or left > FACT_HORIZON_DAYS or (left == 0 and f.task in shown):
            continue
        when = "today" if left == 0 else "tomorrow" if left == 1 else f.date.strftime("%a %d %b")
        line = f"[{f.project}] {when}{' at ' + f.time if f.time else ''}: {f.text} ({'task #' + str(f.task) if f.task else 'not in Taskclaw'})"
        (near if left <= 1 else later).append(line)
    return near, later


def build(tasks: list[dict[str, Any]], desk: dict[str, Any], mail: dict[str, Any], now: dt.datetime, last_brief: str,
          facts: list[projects.Fact] | None = None, mismatches: list[str] | None = None, vault_error: str = "") -> str:
    today = now.date()
    out = [f"MORNING FACT SHEET for {now.strftime('%A %d %B %Y')}, gathered {now.strftime('%H:%M')}. Last brief: {last_brief or 'none yet'}.", ""]

    planned = today_tasks(tasks, today)
    out.append(f"TODAY ({len(planned)} open):")
    out += [f"  #{t['id']} {t['title']}" + (f" at {t['whenTime']}" if t.get("whenTime") else "") + (" | DUE TODAY" if _date(t.get("deadline")) == today else "") + (f" | notes: {t['notes'][:200]}" if t.get("notes") else "") for t in planned[:MAX_TODAY]] or ["  (nothing planned for today)"]
    if len(planned) > MAX_TODAY:
        out.append(f"  ... and {len(planned) - MAX_TODAY} more")

    timed = tomorrow_timed(tasks, today)
    if timed:
        out += ["", "TOMORROW, fixed times:"] + [f"  #{t['id']} {t['title']} at {t['whenTime']}" for t in timed]

    if vault_error:
        out += ["", f"SECOND BRAIN: could not be read, so dated facts from project notes are missing today: {vault_error}"]
    else:
        near, later = fact_lines(facts or [], tasks, today)
        if near:
            out += ["", "FROM THE SECOND BRAIN, today and tomorrow:"] + [f"  {line}" for line in near]
        if later:
            out += ["", "FROM THE SECOND BRAIN, later this week:"] + [f"  {line}" for line in later]

    out += ["", "DEADLINES, next 7 days:"] + ([f"  {line}" for line in deadline_lines(tasks, desk, today)] or ["  (none)"])

    cutoff = last_brief or (now - dt.timedelta(hours=24)).isoformat(timespec="seconds")
    handled = [(k, v) for k, v in since(mail.get("messages", {}), "done_at", cutoff) if v.get("result")]
    decided = since(desk, "decided_at", cutoff)
    out += ["", "DONE BY TRENCHVIS since the last brief:"]
    out += [f"  mail from {v.get('sender', '?')}: {v['result']}" for _, v in handled]
    out += [f"  deadline #{k}: {v.get('state')} - {v.get('note', '')}" for k, v in decided]
    if not handled and not decided:
        out.append("  (nothing)")

    waiting = [f"  deadline #{k}: {v.get('note', '')}" for k, v in sorted(desk.items()) if v.get("state") == "needs" and any(str(t["id"]) == k and _open(t) for t in tasks)]
    # Unanswered sender questions are mostly low-value mail; a count is enough, the list is on request.
    open_asks = sum(1 for v in mail.get("asked", {}).values() if v.get("state") in ("asking", "asked"))
    out += ["", "WAITING ON MARK:"] + (waiting or ["  (nothing)"])

    stale = stale_count(tasks, today)
    housekeeping = []
    if stale:
        housekeeping.append(f"  {stale} open tasks are older than {STALE_AFTER_DAYS} days and were never closed or moved.")
    if open_asks:
        housekeeping.append(f"  {open_asks} mail senders are waiting for a yes or no on reading them.")
    if mismatches:
        housekeeping.append(f"  Taskclaw and the second brain disagree in {len(mismatches)} places:")
        housekeeping += [f"    - {line}" for line in mismatches[:MAX_MISMATCHES]]
        if len(mismatches) > MAX_MISMATCHES:
            housekeeping.append(f"    ... and {len(mismatches) - MAX_MISMATCHES} more (run projects.py check)")
    if housekeeping:
        out += ["", "HOUSEKEEPING (not urgent, not an ask):"] + housekeeping
    return "\n".join(out)


# ---- command ----------------------------------------------------------------------------

def _load(path: pathlib.Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="morning_brief.py", description=__doc__.split("\n")[0])
    parser.add_argument("--mark", action="store_true", help="record this brief's time so the next one reports only what is new")
    args = parser.parse_args(argv)
    now = dt.datetime.now()
    state = _load(BRIEF_STATE)
    try:
        board = deadline_desk.fetch_board()
        facts: list[projects.Fact] = []
        mismatches: list[str] = []
        vault_error = ""
        try:
            plist, notes, facts = projects.load()
            mismatches = projects.check(plist, notes, facts, board, now.date())
        except (ValueError, OSError) as exc:
            # The brief still goes out; the sheet says in plain words that the vault part is missing.
            vault_error = str(exc)
        print(build(deadline_desk.board_tasks(board), _load(DESK_ITEMS), _load(MAIL_ITEMS), now, state.get("last_brief", ""), facts, mismatches, vault_error))
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        print(f"morning_brief: could not gather the facts: {exc}", file=sys.stderr)
        return 2
    if args.mark:
        BRIEF_STATE.parent.mkdir(parents=True, exist_ok=True)
        BRIEF_STATE.write_text(json.dumps({"last_brief": now.isoformat(timespec="seconds")}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
