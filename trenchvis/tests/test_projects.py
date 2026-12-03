import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import morning_brief as m  # noqa: E402
import projects as p  # noqa: E402

TODAY = dt.date(2026, 12, 3)
REGISTRY = """---
title: Projects
---
# Projects

```json
[
  {"key": "internship", "title": "Internship", "status": "active", "folder": "40-projects/internship",
   "state_note": "internship-current-state.md", "taskclaw_area": "University", "owner": "Trenchvis",
   "alone": ["read sources"], "ask": ["send mail"], "sources": ["Apple Mail"]},
  {"key": "content", "title": "Content", "status": "active", "folder": "40-projects/content",
   "state_note": "content-current-state.md", "taskclaw_area": "Social", "owner": "LinkedIn Writer"},
  {"key": "memecoins", "title": "Memecoins", "status": "parked", "folder": "40-projects/memecoins", "owner": "Mark"}
]
```
"""
NOTE = """---
title: Internship
updated: 2026-12-02
---
# Internship

## Upcoming
Dated facts only.
- 2026-12-03 14:30 | Call with Joël | task #117
- 2026-12-04 | Send the proposal form
- 2026-12-20 | Far away thing

## Other
- 2026-99-99 this line is outside Upcoming and is ignored
"""


def task(tid, title, **extra):
    return {"id": tid, "title": title, "status": "scheduled", "areaId": 3, "whenDate": None, "whenTime": None, "deadline": None, **extra}


BOARD = {
    "areas": [{"id": 3, "name": "University"}, {"id": 7, "name": "Personal"}],
    "today": [task(117, "Meeting with Joël", whenDate="2026-12-03", whenTime="14:30")],
    "upcoming": [task(130, "Buy milk", areaId=7), task(131, "Finished", status="done")],
}


class RegistryTest(unittest.TestCase):
    def test_reads_projects_from_the_json_block(self):
        projects = p.parse_registry(REGISTRY)
        self.assertEqual([x.key for x in projects], ["internship", "content", "memecoins"])
        self.assertEqual(projects[0].alone, ("read sources",))
        self.assertIsNone(projects[2].state_note)

    def test_rejects_missing_block_bad_status_and_duplicates(self):
        with self.assertRaisesRegex(ValueError, "no json block"):
            p.parse_registry("# Projects\nnothing here")
        with self.assertRaisesRegex(ValueError, "status 'live'"):
            p.parse_registry(REGISTRY.replace('"status": "parked"', '"status": "live"'))
        with self.assertRaisesRegex(ValueError, "appears twice"):
            p.parse_registry(REGISTRY.replace('"key": "content"', '"key": "internship"'))
        with self.assertRaisesRegex(ValueError, "missing owner"):
            p.parse_registry(REGISTRY.replace(', "owner": "Mark"', ""))


class UpcomingTest(unittest.TestCase):
    def test_reads_dated_lines_with_optional_time_and_task(self):
        facts = p.parse_upcoming(NOTE, "internship")
        self.assertEqual([(f.date.isoformat(), f.time, f.text, f.task) for f in facts], [
            ("2026-12-03", "14:30", "Call with Joël", 117),
            ("2026-12-04", None, "Send the proposal form", None),
            ("2026-12-20", None, "Far away thing", None),
        ])

    def test_a_malformed_line_is_an_error_not_skipped(self):
        with self.assertRaisesRegex(ValueError, "unreadable Upcoming line"):
            p.parse_upcoming("## Upcoming\n- next Thursday | Call\n", "x")
        with self.assertRaisesRegex(ValueError, "impossible date"):
            p.parse_upcoming("## Upcoming\n- 2026-13-40 | Call\n", "x")

    def test_no_upcoming_heading_means_no_facts(self):
        self.assertEqual(p.parse_upcoming("# Note\n- 2026-12-03 | elsewhere\n", "x"), [])

    def test_updated_date_comes_from_the_header(self):
        self.assertEqual(p.note_updated(NOTE), dt.date(2026, 12, 2))
        self.assertIsNone(p.note_updated("# no header\nupdated: 2026-12-02"))


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.projects = p.parse_registry(REGISTRY)
        self.facts = p.parse_upcoming(NOTE, "internship")
        self.notes = {"internship": NOTE, "content": None}

    def problems(self, **over):
        args = {"projects": self.projects, "notes": self.notes, "facts": self.facts, "board": BOARD, "today": TODAY, **over}
        return p.check(args["projects"], args["notes"], args["facts"], args["board"], args["today"])

    def test_reports_each_kind_of_disagreement(self):
        text = "\n".join(self.problems())
        self.assertIn("content: state note 40-projects/content/content-current-state.md does not exist", text)
        self.assertIn("content: Taskclaw has no area named 'Social' (it has: Personal, University)", text)
        self.assertIn("internship: 'Send the proposal form' on 2026-12-04 has no Taskclaw task", text)
        self.assertIn("1 open tasks belong to no active project", text)
        self.assertNotIn("Call with Joël", text)  # linked, open, same date
        self.assertNotIn("Far away thing", text)  # too far ahead to need a task yet
        self.assertNotIn("memecoins", text)  # parked projects are not checked

    def test_linked_task_must_be_open_and_on_the_same_date(self):
        moved = {**BOARD, "today": [task(117, "Meeting with Joël", whenDate="2026-12-05")]}
        self.assertIn("points at task #117, which is planned for 2026-12-05", "\n".join(self.problems(board=moved)))
        gone = {**BOARD, "today": []}
        self.assertIn("points at task #117, which is not an open task", "\n".join(self.problems(board=gone)))

    def test_old_notes_and_past_facts_are_flagged(self):
        text = "\n".join(self.problems(today=dt.date(2026, 12, 30)))
        self.assertIn("internship: state note was last updated 2026-12-02, more than 14 days ago", text)
        self.assertIn("'Call with Joël' on 2026-12-03 is in the past and still listed under Upcoming", text)

    def test_project_tasks_are_the_open_ones_in_its_area(self):
        self.assertEqual([t["id"] for t in p.project_tasks(self.projects[0], BOARD)], [117])
        self.assertEqual(p.project_tasks(self.projects[2], BOARD), [])


class LoadTest(unittest.TestCase):
    def test_loads_list_notes_and_facts_from_a_vault(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            (vault / "90-systems").mkdir()
            (vault / "90-systems" / "projects.md").write_text(REGISTRY, encoding="utf-8")
            (vault / "40-projects" / "internship").mkdir(parents=True)
            (vault / "40-projects" / "internship" / "internship-current-state.md").write_text(NOTE, encoding="utf-8")
            projects, notes, facts = p.load(vault)
            self.assertEqual(len(projects), 3)
            self.assertIsNone(notes["content"])
            self.assertEqual(len(facts), 3)
            self.assertIn("open Taskclaw tasks:\n    - #117 Meeting with Joël | planned 2026-12-03", p.render_project(projects[0], vault, p.project_tasks(projects[0], BOARD), facts))

    def test_missing_project_list_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(FileNotFoundError, "project list not found"):
            p.load(Path(tmp))


class BriefTest(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 3, 9, 30)

    def test_brief_shows_vault_facts_and_skips_ones_already_in_today(self):
        facts = p.parse_upcoming(NOTE, "internship")
        tasks = [task(117, "Meeting with Joël", whenDate="2026-12-03", whenTime="14:30")]
        text = m.build(tasks, {}, {}, self.NOW, "", facts, ["a", "b"])
        self.assertNotIn("Call with Joël", text)
        self.assertIn("FROM THE SECOND BRAIN, today and tomorrow:\n  [internship] tomorrow: Send the proposal form (not in Taskclaw)", text)
        self.assertNotIn("Far away thing", text)
        self.assertIn("Taskclaw and the second brain disagree in 2 places:", text)

    def test_unlinked_fact_today_is_shown_with_its_time(self):
        facts = [p.Fact("internship", TODAY, "14:30", "Call with Joël", None)]
        self.assertIn("[internship] today at 14:30: Call with Joël (not in Taskclaw)", m.build([], {}, {}, self.NOW, "", facts))

    def test_unreadable_vault_is_said_out_loud(self):
        text = m.build([], {}, {}, self.NOW, "", vault_error="project list not found at /x")
        self.assertIn("SECOND BRAIN: could not be read", text)
        self.assertIn("project list not found at /x", text)


if __name__ == "__main__":
    unittest.main()
