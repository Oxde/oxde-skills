import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import morning_brief as m  # noqa: E402

NOW = dt.datetime(2026, 12, 2, 9, 30)
TODAY = NOW.date()


def task(tid, title, **extra):
    return {"id": tid, "title": title, "status": "scheduled", "notes": "", "deadline": None, "whenDate": None, "whenTime": None, **extra}


TASKS = [
    task(117, "Meeting with Joël", whenDate="2026-12-03", whenTime="14:30"),
    task(120, "Gym", whenDate="2026-12-02", whenTime="18:00"),
    task(121, "Write report", whenDate="2026-12-02"),
    task(122, "Essay", deadline="2026-12-05"),
    task(123, "Form", deadline="2026-12-02", whenDate="2026-11-30"),
    task(124, "Old thing", whenDate="2026-10-01"),
    task(125, "Finished", whenDate="2026-12-02", status="done"),
    task(126, "Far away", deadline="2027-01-20"),
]
DESK = {
    "122": {"state": "prepped", "note": "requirements checklist", "decided_at": "2026-12-01T20:00:00"},
    "123": {"state": "needs", "note": "asked for the form link", "decided_at": "2026-11-30T10:00:00"},
}
MAIL = {
    "messages": {
        "1": {"state": "done", "result": "Draft reply saved", "sender": "Joël <j@usmedia.nl>", "done_at": "2026-12-01T22:10:00"},
        "2": {"state": "done", "result": "Old one", "sender": "x@y.nl", "done_at": "2026-11-29T08:00:00"},
        "3": {"state": "skipped"},
    },
    "asked": {"AB12": {"address": "new@person.com", "state": "asked"}, "CD34": {"address": "ok@person.com", "state": "answered"}},
}


class PickTest(unittest.TestCase):
    def test_today_is_planned_or_due_today_timed_first_and_open_only(self):
        self.assertEqual([t["id"] for t in m.today_tasks(TASKS, TODAY)], [120, 121, 123])

    def test_tomorrow_lists_only_fixed_times(self):
        self.assertEqual([t["id"] for t in m.tomorrow_timed(TASKS, TODAY)], [117])

    def test_stale_counts_old_open_tasks(self):
        self.assertEqual(m.stale_count(TASKS, TODAY), 1)

    def test_deadline_lines_say_where_each_one_stands(self):
        lines = m.deadline_lines(TASKS, DESK, TODAY)
        self.assertEqual(len(lines), 2)
        self.assertIn("#123 Form | due 2026-12-02 (TODAY) | waiting on Mark: asked for the form link", lines[0])
        self.assertIn("(in 3 days) | prep ready: requirements checklist", lines[1])


class BuildTest(unittest.TestCase):
    def test_only_work_since_the_last_brief_is_reported(self):
        text = m.build(TASKS, DESK, MAIL, NOW, "2026-12-01T09:30:00")
        self.assertIn("mail from Joël <j@usmedia.nl>: Draft reply saved", text)
        self.assertIn("deadline #122: prepped - requirements checklist", text)
        self.assertNotIn("Old one", text)
        self.assertNotIn("deadline #123: needs", text)

    def test_waiting_on_mark_lists_open_asks_only(self):
        text = m.build(TASKS, DESK, MAIL, NOW, "2026-12-01T09:30:00")
        waiting = text.split("WAITING ON MARK:")[1]
        self.assertIn("deadline #123: asked for the form link", waiting)
        self.assertNotIn("mail senders", waiting.split("HOUSEKEEPING")[0])
        self.assertIn("1 mail senders are waiting", waiting.split("HOUSEKEEPING")[1])
        self.assertNotIn("new@person.com", waiting)

    def test_empty_day_still_produces_a_sheet(self):
        text = m.build([], {}, {}, NOW, "")
        self.assertIn("(nothing planned for today)", text)
        self.assertIn("Last brief: none yet", text)
        self.assertNotIn("HOUSEKEEPING", text)

    def test_first_brief_looks_back_one_day(self):
        text = m.build(TASKS, DESK, MAIL, NOW, "")
        self.assertIn("Draft reply saved", text)
        self.assertNotIn("Old one", text)


if __name__ == "__main__":
    unittest.main()
