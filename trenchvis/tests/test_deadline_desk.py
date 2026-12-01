import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deadline_desk as d  # noqa: E402

TODAY = dt.date(2026, 12, 1)


def task(tid, title, deadline, **extra):
    return {"id": tid, "title": title, "deadline": deadline, "status": "scheduled", "notes": "", **extra}


TASKS = [
    task(115, "Research 4 — complete and submit work", "2026-12-01"),
    task(89, "Complete move logistics", "2026-12-20"),
    task(82, "Exam — GIS", "2026-11-05"),
    task(90, "Essay", "2026-12-05"),
    task(91, "Done thing", "2026-12-02", status="done"),
    {"id": 92, "title": "No deadline", "deadline": None, "status": "today"},
]


class SlugTest(unittest.TestCase):
    def test_slug_never_ends_with_a_dash(self):
        self.assertEqual(d.slug("Secure a written Amsterdam-area room or apartment agreement"), "secure-a-written-amsterdam-area-room-or")
        self.assertEqual(d.slug("—"), "task")


class EligibleTest(unittest.TestCase):
    def test_only_open_tasks_inside_the_window_soonest_first(self):
        self.assertEqual([t["id"] for t in d.eligible(TASKS, TODAY)], [115, 90])

    def test_yesterday_still_counts_and_older_does_not(self):
        got = d.eligible([task(1, "a", "2026-11-30"), task(2, "b", "2026-11-29")], TODAY)
        self.assertEqual([t["id"] for t in got], [1])

    def test_unreadable_deadline_raises_with_the_task_id(self):
        with self.assertRaisesRegex(ValueError, "task 5"):
            d.eligible([task(5, "x", "soon")], TODAY)


class PlanTest(unittest.TestCase):
    def test_new_task_is_assessed_then_stays_quiet_after_a_verdict(self):
        items = {}
        first = d.plan(TASKS, items, TODAY - dt.timedelta(days=3), {})
        self.assertEqual([r["id"] for r in first["assess"]], ["115", "90"])
        for t in (TASKS[0], TASKS[3]):
            d.record(items, str(t["id"]), "needs", "asked for the brief", d.signature(t, []), "2026-11-28T10:00:00")
        again = d.plan(TASKS, items, TODAY - dt.timedelta(days=3), {})
        self.assertEqual(d.render(again), d.NOTHING)

    def test_shared_material_or_changed_notes_reopen_the_task(self):
        items = {}
        d.record(items, "90", "needs", "asked for the brief", d.signature(TASKS[3], []), "2026-11-28T10:00:00")
        shared = d.plan([TASKS[3]], items, TODAY, {"90": ["brief.pdf:100:1"]})
        self.assertEqual(shared["assess"][0]["reason"], "task or shared material changed")
        items2 = {}
        d.record(items2, "90", "none", "nothing to prepare", d.signature(TASKS[3], []), "2026-11-28T10:00:00")
        edited = dict(TASKS[3], notes="Rubric is in Moodle week 6")
        self.assertEqual(len(d.plan([edited], items2, TODAY, {})["assess"]), 1)

    def test_last_call_fires_once_when_a_day_is_left(self):
        items = {}
        d.record(items, "90", "none", "nothing to prepare", d.signature(TASKS[3], []), "2026-11-28T10:00:00")
        self.assertEqual(d.plan([TASKS[3]], items, dt.date(2026, 12, 3), {})["last_call"], [])
        self.assertEqual(len(d.plan([TASKS[3]], items, dt.date(2026, 12, 4), {})["last_call"]), 1)
        items["90"]["last_call"] = "now"
        self.assertEqual(d.plan([TASKS[3]], items, dt.date(2026, 12, 5), {})["last_call"], [])

    def test_no_last_call_when_the_ask_itself_came_in_the_final_day(self):
        items = {}
        d.record(items, "90", "needs", "asked for the brief", d.signature(TASKS[3], []), "2026-12-04T01:07:00")
        self.assertEqual(d.render(d.plan([TASKS[3]], items, dt.date(2026, 12, 4), {})), d.NOTHING)
        self.assertEqual(d.render(d.plan([TASKS[3]], items, dt.date(2026, 12, 5), {})), d.NOTHING)

    def test_unanswered_assessment_goes_stuck_once_and_resets_on_change(self):
        items = {}
        for attempt in (1, 2, 3):
            self.assertEqual(d.plan([TASKS[3]], items, TODAY, {})["assess"][0]["attempt"], attempt)
        fourth = d.plan([TASKS[3]], items, TODAY, {})
        self.assertEqual((fourth["assess"], len(fourth["stuck"])), ([], 1))
        self.assertEqual(d.render(d.plan([TASKS[3]], items, TODAY, {})), d.NOTHING)
        self.assertEqual(d.plan([TASKS[3]], items, TODAY, {"90": ["new.pdf:1:1"]})["assess"][0]["attempt"], 1)

    def test_render_is_stable_and_names_each_group(self):
        result = d.plan(TASKS, {}, TODAY, {})
        text = d.render(result)
        self.assertIn("ASSESS", text)
        self.assertIn("115 | due 2026-12-01 | Research 4", text)
        self.assertEqual(d.render({"assess": [], "last_call": [], "stuck": []}), d.NOTHING)


class RecordTest(unittest.TestCase):
    def test_verdict_needs_a_note_and_a_known_name(self):
        with self.assertRaises(ValueError):
            d.record({}, "1", "ready", "  ", "s", "2026-11-28T10:00:00")
        with self.assertRaises(ValueError):
            d.record({}, "1", "maybe", "x", "s", "2026-11-28T10:00:00")

    def test_history_is_kept(self):
        items = {}
        d.record(items, "1", "needs", "asked for brief", "s1", "2026-11-28T10:00:00")
        d.record(items, "1", "ready", "checklist written", "s2", "2026-11-29T10:00:00")
        self.assertEqual(items["1"]["state"], "prepped")
        self.assertEqual([h["verdict"] for h in items["1"]["history"]], ["needs", "ready"])


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        self.packs = home / "packs"
        self.patches = [mock.patch.object(d, "ITEMS", home / "items.json"), mock.patch.object(d, "PACKS", self.packs),
                        mock.patch.object(d, "fetch_tasks", return_value=TASKS),
                        mock.patch.object(d, "fetch_task", side_effect=lambda tid: next(t for t in TASKS if str(t["id"]) == str(tid)))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_ready_is_refused_without_a_prep_file(self):
        with mock.patch("sys.stderr"), mock.patch("builtins.print"):
            self.assertEqual(d.main(["verdict", "90", "ready", "--note", "did it"]), 3)
            folder = d.pack_dir(TASKS[3]); folder.mkdir(parents=True); (folder / "prep.md").write_text("# prep")
            self.assertEqual(d.main(["verdict", "90", "ready", "--note", "checklist written"]), 0)
        self.assertEqual(json.loads(d.ITEMS.read_text())["90"]["state"], "prepped")

    def test_pending_does_not_count_an_attempt_and_scan_does(self):
        with mock.patch("builtins.print"), mock.patch.object(d.dt, "date", wraps=dt.date) as fake:
            fake.today.return_value = TODAY
            d.main(["pending"])
            self.assertFalse(d.ITEMS.exists())
            d.main(["scan"])
        self.assertEqual(json.loads(d.ITEMS.read_text())["90"]["attempts"], 1)

    def test_dropping_a_file_into_context_changes_the_signature(self):
        before = d.signature(TASKS[3], d.context_listing(TASKS[3]))
        folder = d.pack_dir(TASKS[3]) / "context"; folder.mkdir(parents=True); (folder / "brief.txt").write_text("the brief")
        self.assertNotEqual(before, d.signature(TASKS[3], d.context_listing(TASKS[3])))


if __name__ == "__main__":
    unittest.main()
