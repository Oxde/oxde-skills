#!/usr/bin/env python3
"""Deadline desk for Trenchvis: decides in code when a deadline needs the agent's attention.

For every open Taskclaw task with a deadline inside the horizon, the agent makes one honest call:

  ready   it has enough context to prepare something useful  -> it does the prep and reports once
  needs   it could help, but only with specific material     -> it asks Mark once, naming each thing
  none    nothing worth preparing                            -> it stays quiet

After that the task is silent until something real changes: Mark shares material into the task's
context folder, the task notes or date change, or the deadline is a day away (one last call).
The scan prints the same text when nothing changed, so no model runs.

State lives in ~/.hermes/state/deadline-desk/items.json. Each task gets a folder under
~/Projects/2ndbrain/40-projects/deadlines/<id>-<slug>/ with context/ (what Mark shared) and
prep.md (what the agent prepared). Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from typing import Any

HOME = pathlib.Path(os.environ.get("DEADLINE_DESK_HOME") or pathlib.Path.home() / ".hermes" / "state" / "deadline-desk")
ITEMS = HOME / "items.json"
PACKS = pathlib.Path(os.environ.get("DEADLINE_DESK_PACKS") or pathlib.Path.home() / "Projects" / "2ndbrain" / "40-projects" / "deadlines")
ENV_FILE = pathlib.Path(os.environ.get("DEADLINE_DESK_ENV") or pathlib.Path.home() / ".hermes" / ".env")
HORIZON_DAYS = 7
GRACE_DAYS = 1
MAX_ATTEMPTS = 3
CLOSED = {"done", "cancelled"}
VERDICTS = {"ready": "prepped", "needs": "needs", "none": "none"}
NOTHING = "Deadline desk: nothing to do."


# ---- pure logic (unit tested) ---------------------------------------------------------

def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "task"


def pack_dir(task: dict[str, Any]) -> pathlib.Path:
    return PACKS / f"{task['id']}-{slug(task['title'])}"


def due_date(task: dict[str, Any]) -> dt.date:
    raw = str(task.get("deadline") or "")[:10]
    try:
        return dt.date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"task {task.get('id')} has an unreadable deadline {task.get('deadline')!r}") from exc


def eligible(tasks: list[dict[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    """Open tasks whose deadline falls between yesterday and the horizon, soonest first."""
    picked = []
    for task in tasks:
        if not task.get("deadline") or task.get("status") in CLOSED or task.get("completedAt"):
            continue
        left = (due_date(task) - today).days
        if -GRACE_DAYS <= left <= HORIZON_DAYS:
            picked.append(task)
    return sorted(picked, key=lambda t: (due_date(t), int(t["id"])))


def signature(task: dict[str, Any], context: list[str]) -> str:
    """Changes when the task's title, date, notes or shared material change."""
    blob = json.dumps([task.get("title"), task.get("deadline"), task.get("dueAt"), task.get("notes") or "", sorted(context)], ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def plan(tasks: list[dict[str, Any]], items: dict[str, Any], today: dt.date, contexts: dict[str, list[str]]) -> dict[str, list[dict[str, Any]]]:
    """Decide what the agent should look at now. Mutates `items` (attempt counters, stuck)."""
    result: dict[str, list[dict[str, Any]]] = {"assess": [], "last_call": [], "stuck": []}
    for task in eligible(tasks, today):
        tid = str(task["id"])
        item = items.setdefault(tid, {"state": "new", "attempts": 0})
        sig = signature(task, contexts.get(tid, []))
        left = (due_date(task) - today).days
        row = {"id": tid, "title": task["title"], "deadline": str(task["deadline"])[:10], "state": item["state"]}
        changed = item["state"] in VERDICTS.values() and item.get("sig") != sig
        if item["state"] == "new" or changed:
            if item.get("attempt_sig") != sig:
                item["attempts"], item["attempt_sig"] = 0, sig
            if item["attempts"] >= MAX_ATTEMPTS:
                if not item.get("stuck_reported"):
                    item["stuck_reported"] = True
                    result["stuck"].append(row)
                continue
            item["attempts"] += 1
            reason = "first look" if item["state"] == "new" else "task or shared material changed"
            result["assess"].append({**row, "reason": reason, "attempt": item["attempts"]})
        elif left <= 1 and not item.get("last_call"):
            # A call made in the final day already told Mark where things stand; do not repeat it.
            decided = dt.date.fromisoformat(item["decided_at"][:10])
            if (due_date(task) - decided).days > 1:
                result["last_call"].append({**row, "days_left": left})
    return result


def render(result: dict[str, list[dict[str, Any]]]) -> str:
    if not any(result.values()):
        return NOTHING
    lines = ["Deadline desk"]
    if result["assess"]:
        lines.append("ASSESS (decide: ready, needs or none):")
        lines += [f"  {r['id']} | due {r['deadline']} | {r['title']} | {r['reason']} | attempt {r['attempt']}" for r in result["assess"]]
    if result["last_call"]:
        lines.append("LAST CALL (one reminder, then record it):")
        lines += [f"  {r['id']} | due {r['deadline']} | {r['title']} | current state: {r['state']}" for r in result["last_call"]]
    if result["stuck"]:
        lines.append("STUCK (tell Mark once):")
        lines += [f"  {r['id']} | due {r['deadline']} | {r['title']}" for r in result["stuck"]]
    return "\n".join(lines)


def record(items: dict[str, Any], tid: str, verdict: str, note: str, sig: str, now: str) -> str:
    if verdict not in VERDICTS:
        raise ValueError(f"unknown verdict {verdict!r}; use one of {sorted(VERDICTS)}")
    if not note.strip():
        raise ValueError(f"verdict {verdict!r} for task {tid} needs a note: what you prepared, what you asked for, or why nothing helps")
    item = items.setdefault(tid, {"attempts": 0})
    item.update({"state": VERDICTS[verdict], "note": note.strip(), "sig": sig, "attempts": 0, "attempt_sig": None, "stuck_reported": False, "decided_at": now})
    item.setdefault("history", []).append({"at": now, "verdict": verdict, "note": note.strip()})
    return f"{tid} -> {VERDICTS[verdict]}"


# ---- Taskclaw and files -----------------------------------------------------------------

def _load(path: pathlib.Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.strip().split("=", 1)
            values[key.removeprefix("export ").strip()] = value.strip().strip("\"'")
    for key in ("TASKCLAW_URL", "TASKCLAW_AGENT_API_TOKEN"):
        if not values.get(key):
            raise RuntimeError(f"{key} is missing from {ENV_FILE}")
    return values


def _get(path: str) -> Any:
    env = _env()
    url = env["TASKCLAW_URL"].rstrip("/") + path
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + env["TASKCLAW_AGENT_API_TOKEN"], "User-Agent": "Mozilla/5.0 deadline-desk"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Taskclaw GET {path} failed with HTTP {exc.code}: {exc.read()[:200]!r}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Taskclaw GET {path} could not connect: {exc.reason}") from exc


def fetch_board() -> dict[str, Any]:
    """The whole dashboard: the task lists plus Taskclaw's areas and projects."""
    return _get("/api/dashboard")


def board_tasks(board: dict[str, Any]) -> list[dict[str, Any]]:
    tasks: dict[str, dict[str, Any]] = {}
    for key in ("inbox", "today", "expired", "upcoming", "anytime", "someday"):
        for task in board.get(key) or []:
            tasks[str(task["id"])] = task
    return list(tasks.values())


def fetch_tasks() -> list[dict[str, Any]]:
    return board_tasks(fetch_board())


def fetch_task(tid: str) -> dict[str, Any]:
    if not str(tid).isdigit():
        raise ValueError(f"task id must be a number, got {tid!r}")
    data = _get(f"/api/tasks/{tid}")
    return data.get("task", data)


def context_listing(task: dict[str, Any]) -> list[str]:
    folder = pack_dir(task) / "context"
    if not folder.is_dir():
        return []
    return sorted(f"{p.relative_to(folder)}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in folder.rglob("*") if p.is_file() and not p.name.startswith("."))


# ---- commands ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deadline_desk.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan", help="print which deadlines need a look now (monitor output)")
    sub.add_parser("pending", help="same list as scan, without counting an attempt")
    s = sub.add_parser("show", help="print one task, its folder and what Mark has shared")
    s.add_argument("id")
    v = sub.add_parser("verdict", help="record the call for a task: ready (prep done), needs (asked Mark) or none")
    v.add_argument("id"); v.add_argument("verdict", choices=sorted(VERDICTS)); v.add_argument("--note", required=True)
    r = sub.add_parser("reminded", help="record that the last-call reminder went out")
    r.add_argument("id")
    args = parser.parse_args(argv)
    items = _load(ITEMS)
    today = dt.date.today()
    now = dt.datetime.now().isoformat(timespec="seconds")
    try:
        if args.cmd in ("scan", "pending"):
            tasks = fetch_tasks()
            contexts = {str(t["id"]): context_listing(t) for t in eligible(tasks, today)}
            working = items if args.cmd == "scan" else json.loads(json.dumps(items))
            result = plan(tasks, working, today, contexts)
            if args.cmd == "scan":
                _save(ITEMS, items)
            print(render(result))
        elif args.cmd == "show":
            task = fetch_task(args.id)
            folder = pack_dir(task)
            (folder / "context").mkdir(parents=True, exist_ok=True)
            item = items.get(str(args.id), {})
            shared = context_listing(task)
            print(f"Task {task['id']}: {task['title']}\nDeadline: {task.get('deadline')} (time, if any, is in the notes)\nStatus: {task.get('status')}\nNotes: {task.get('notes') or '(none)'}\n")
            print(f"Folder: {folder}\nShared by Mark in context/: " + (", ".join(x.split(':')[0] for x in shared) if shared else "(nothing yet)"))
            print(f"Prep file: {folder / 'prep.md'}" + ("" if (folder / "prep.md").exists() else " (not written yet)"))
            print(f"Earlier call: {item.get('state', 'new')}" + (f" - {item['note']}" if item.get("note") else ""))
        elif args.cmd == "verdict":
            task = fetch_task(args.id)
            if args.verdict == "ready" and not (pack_dir(task) / "prep.md").is_file():
                print(f"deadline_desk: refused. 'ready' means the prep exists, but {pack_dir(task) / 'prep.md'} is missing.", file=sys.stderr)
                return 3
            print(record(items, str(args.id), args.verdict, args.note, signature(task, context_listing(task)), now))
            _save(ITEMS, items)
        elif args.cmd == "reminded":
            items.setdefault(str(args.id), {"state": "new", "attempts": 0})["last_call"] = now
            _save(ITEMS, items)
            print(f"{args.id} -> last call recorded")
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        print(f"deadline_desk: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
