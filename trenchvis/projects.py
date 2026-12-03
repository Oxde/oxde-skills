#!/usr/bin/env python3
"""One project list for Taskclaw, the second brain and Hermes.

A project is the thing all three share. The list lives in the vault at 90-systems/projects.md
and says, per project: which Taskclaw area holds its tasks, which vault folder and state note
hold what is known, which agent owns it, what he may do alone and what he must ask.

Dated facts live in each state note under a `## Upcoming` heading, one per line:

  - 2026-12-03 14:30 | Call with Joël about the research question | task #117

The time and the task are optional. This module reads the list and those lines, and reports
where Taskclaw and the vault disagree. Nothing here writes to the vault or to Taskclaw.
Standard library only.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import pathlib
import re
import sys
from typing import Any

VAULT = pathlib.Path(os.environ.get("TRENCHVIS_VAULT") or pathlib.Path.home() / "Projects" / "2ndbrain")
REGISTRY = "90-systems/projects.md"
STATUSES = {"active", "parked"}
STALE_NOTE_DAYS = 14
LINK_WITHIN_DAYS = 14
CLOSED = {"done", "cancelled"}
BOARD_LISTS = ("inbox", "today", "expired", "upcoming", "agenda", "anytime", "someday")
UPCOMING_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))? \| (.+?)(?: \| task #(\d+))?$")
JSON_BLOCK = re.compile(r"```json\n(.*?)\n```", re.S)


@dataclasses.dataclass(frozen=True)
class Project:
    key: str
    title: str
    status: str
    folder: str
    state_note: str | None
    taskclaw_area: str | None
    owner: str
    alone: tuple[str, ...]
    ask: tuple[str, ...]
    sources: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class Fact:
    project: str
    date: dt.date
    time: str | None
    text: str
    task: int | None


# ---- pure logic (unit tested) ---------------------------------------------------------

def parse_registry(text: str) -> list[Project]:
    """The project list is the first json block in the note."""
    found = JSON_BLOCK.search(text)
    if not found:
        raise ValueError(f"{REGISTRY} has no json block with the project list")
    try:
        rows = json.loads(found.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{REGISTRY}: the project list is not valid JSON: {exc}") from exc
    if not isinstance(rows, list):
        raise ValueError(f"{REGISTRY}: the project list must be a JSON array, got {type(rows).__name__}")
    projects: list[Project] = []
    for row in rows:
        missing = [k for k in ("key", "title", "status", "folder", "owner") if not row.get(k)]
        if missing:
            raise ValueError(f"{REGISTRY}: project {row.get('key')!r} is missing {', '.join(missing)}")
        if row["status"] not in STATUSES:
            raise ValueError(f"{REGISTRY}: project {row['key']!r} has status {row['status']!r}, expected one of {sorted(STATUSES)}")
        if any(p.key == row["key"] for p in projects):
            raise ValueError(f"{REGISTRY}: project key {row['key']!r} appears twice")
        projects.append(Project(
            key=row["key"], title=row["title"], status=row["status"], folder=row["folder"].strip("/"),
            state_note=row.get("state_note") or None, taskclaw_area=row.get("taskclaw_area") or None, owner=row["owner"],
            alone=tuple(row.get("alone") or ()), ask=tuple(row.get("ask") or ()), sources=tuple(row.get("sources") or ()),
        ))
    return projects


def parse_upcoming(text: str, project: str) -> list[Fact]:
    """Dated lines under `## Upcoming`. A list line that does not fit the format is an error, not skipped."""
    facts: list[Fact] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip().lower() == "## upcoming"
            continue
        if not inside or not line.startswith("- "):
            continue
        found = UPCOMING_LINE.match(line.rstrip())
        if not found:
            raise ValueError(f"{project}: unreadable Upcoming line {line!r}, expected '- YYYY-MM-DD [HH:MM] | what [| task #N]'")
        try:
            day = dt.date.fromisoformat(found.group(1))
        except ValueError as exc:
            raise ValueError(f"{project}: impossible date in Upcoming line {line!r}") from exc
        facts.append(Fact(project, day, found.group(2), found.group(3).strip(), int(found.group(4)) if found.group(4) else None))
    return sorted(facts, key=lambda f: (f.date, f.time or "99:99", f.text))


def note_updated(text: str) -> dt.date | None:
    """The `updated:` date in a note's YAML header."""
    if not text.startswith("---"):
        return None
    for line in text.split("\n---", 1)[0].splitlines():
        if line.startswith("updated:"):
            try:
                return dt.date.fromisoformat(line.split(":", 1)[1].strip()[:10])
            except ValueError:
                return None
    return None


def open_tasks(board: dict[str, Any]) -> list[dict[str, Any]]:
    tasks: dict[str, dict[str, Any]] = {}
    for key in BOARD_LISTS:
        for task in board.get(key) or []:
            if task.get("status") not in CLOSED and not task.get("completedAt"):
                tasks[str(task["id"])] = task
    return list(tasks.values())


def area_ids(board: dict[str, Any]) -> dict[str, int]:
    return {str(a["name"]).lower(): int(a["id"]) for a in board.get("areas") or []}


def project_tasks(project: Project, board: dict[str, Any]) -> list[dict[str, Any]]:
    """Open tasks in the project's Taskclaw area."""
    area = area_ids(board).get((project.taskclaw_area or "").lower())
    return [t for t in open_tasks(board) if area is not None and t.get("areaId") == area]


def check(projects: list[Project], notes: dict[str, str | None], facts: list[Fact], board: dict[str, Any], today: dt.date) -> list[str]:
    """Every place where the project list, the state notes and Taskclaw disagree."""
    problems: list[str] = []
    areas = area_ids(board)
    tasks = {int(t["id"]): t for t in open_tasks(board)}
    active = [p for p in projects if p.status == "active"]
    for p in active:
        if not p.state_note:
            problems.append(f"{p.key}: no state note is set in the project list")
        elif notes.get(p.key) is None:
            problems.append(f"{p.key}: state note {p.folder}/{p.state_note} does not exist")
        else:
            updated = note_updated(notes[p.key] or "")
            if updated is None:
                problems.append(f"{p.key}: state note has no 'updated:' date")
            elif (today - updated).days > STALE_NOTE_DAYS:
                problems.append(f"{p.key}: state note was last updated {updated.isoformat()}, more than {STALE_NOTE_DAYS} days ago")
        if not p.taskclaw_area:
            problems.append(f"{p.key}: no Taskclaw area is set, so its tasks cannot be found")
        elif p.taskclaw_area.lower() not in areas:
            problems.append(f"{p.key}: Taskclaw has no area named {p.taskclaw_area!r} (it has: {', '.join(sorted(a['name'] for a in board.get('areas') or [])) or 'none'})")
    for f in facts:
        label = f"{f.project}: '{f.text}' on {f.date.isoformat()}"
        if f.date < today - dt.timedelta(days=1):
            problems.append(f"{label} is in the past and still listed under Upcoming")
            continue
        if f.task is None:
            if (f.date - today).days <= LINK_WITHIN_DAYS:
                problems.append(f"{label} has no Taskclaw task")
            continue
        task = tasks.get(f.task)
        if task is None:
            problems.append(f"{label} points at task #{f.task}, which is not an open task")
        elif f.date.isoformat() not in (str(task.get("whenDate") or "")[:10], str(task.get("deadline") or "")[:10]):
            problems.append(f"{label} points at task #{f.task}, which is planned for {task.get('whenDate') or 'no date'} with deadline {task.get('deadline') or 'none'}")
    mapped = {areas[p.taskclaw_area.lower()] for p in active if p.taskclaw_area and p.taskclaw_area.lower() in areas}
    loose = sum(1 for t in tasks.values() if t.get("areaId") not in mapped)
    if loose:
        problems.append(f"{loose} open tasks belong to no active project")
    return problems


# ---- vault reading ------------------------------------------------------------------------

def load(vault: pathlib.Path = VAULT) -> tuple[list[Project], dict[str, str | None], list[Fact]]:
    """The project list, each active project's state note text, and every dated fact."""
    registry = vault / REGISTRY
    if not registry.is_file():
        raise FileNotFoundError(f"project list not found at {registry}")
    projects = parse_registry(registry.read_text(encoding="utf-8"))
    notes: dict[str, str | None] = {}
    facts: list[Fact] = []
    for p in projects:
        if p.status != "active" or not p.state_note:
            continue
        path = vault / p.folder / p.state_note
        notes[p.key] = path.read_text(encoding="utf-8") if path.is_file() else None
        if notes[p.key] is not None:
            facts += parse_upcoming(notes[p.key] or "", p.key)
    return projects, notes, sorted(facts, key=lambda f: (f.date, f.time or "99:99", f.project))


def render_project(p: Project, vault: pathlib.Path, tasks: list[dict[str, Any]] | None, facts: list[Fact]) -> str:
    out = [f"{p.title} ({p.key}), {p.status}, owner {p.owner}",
           f"  vault folder: {vault / p.folder}",
           f"  state note:   {vault / p.folder / p.state_note if p.state_note else 'none'}",
           f"  Taskclaw area: {p.taskclaw_area or 'none set'}"]
    out += ["  may do alone:"] + [f"    - {x}" for x in p.alone] if p.alone else []
    out += ["  must ask Mark first:"] + [f"    - {x}" for x in p.ask] if p.ask else []
    out += ["  sources:"] + [f"    - {x}" for x in p.sources] if p.sources else []
    mine = [f for f in facts if f.project == p.key]
    out += ["  upcoming in the state note:"] + ([f"    - {f.date.isoformat()}{' ' + f.time if f.time else ''} | {f.text}" + (f" | task #{f.task}" if f.task else " | no task") for f in mine] or ["    (none)"])
    if tasks is not None:
        out += ["  open Taskclaw tasks:"] + ([f"    - #{t['id']} {t['title']}" + (f" | planned {t['whenDate']}" if t.get("whenDate") else "") + (f" | due {t['deadline']}" if t.get("deadline") else "") for t in tasks] or ["    (none)"])
    return "\n".join(out)


# ---- commands ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="projects.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="the projects, one line each")
    show = sub.add_parser("show", help="one project: its rules, state note, dated facts and open tasks")
    show.add_argument("key")
    sub.add_parser("check", help="where the project list, the state notes and Taskclaw disagree")
    args = parser.parse_args(argv)
    try:
        projects, notes, facts = load()
        if args.cmd == "list":
            for p in projects:
                print(f"{p.key:24} {p.status:7} owner {p.owner:16} area {p.taskclaw_area or '-':12} {p.folder}/{p.state_note or ''}")
            return 0
        import deadline_desk  # Taskclaw access lives there; imported late so list works without it
        board = deadline_desk.fetch_board()
        if args.cmd == "show":
            match = [p for p in projects if p.key == args.key]
            if not match:
                raise ValueError(f"no project {args.key!r}; known: {', '.join(p.key for p in projects)}")
            print(render_project(match[0], VAULT, project_tasks(match[0], board), facts))
            return 0
        problems = check(projects, notes, facts, board, dt.date.today())
        print("\n".join(problems) if problems else "Projects: Taskclaw and the second brain agree.")
        return 0
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        print(f"projects: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    sys.exit(main())
