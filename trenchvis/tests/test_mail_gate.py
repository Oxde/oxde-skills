import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mail_gate as g  # noqa: E402

POLICY = {"always": ["inholland.nl", "joel.wijngaarde@usmedia.nl"], "never": ["bunq.com", "mum@example.com"], "once": {}, "version": 1}
ROWS = [
    {"id": "10", "date": "d", "sender": "Joël Wijngaarde <joel.wijngaarde@usmedia.nl>", "subject": "Re: Graduation project proposal"},
    {"id": "11", "date": "d", "sender": "debiteurenbeheer@inholland.nl", "subject": "Direct debit failed"},
    {"id": "12", "date": "d", "sender": "bunq <no-reply@update.bunq.com>", "subject": "Your trial ends"},
    {"id": "13", "date": "d", "sender": "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", "subject": "21 jobs"},
    {"id": "14", "date": "d", "sender": "Laurianne Vink <laurianne@recruitee-mail.com>", "subject": "A reply to your application"},
    {"id": "15", "date": "d", "sender": "Albert Taminiau <albert.taminiau@usmedia.nl>", "subject": "internship"},
    {"id": "16", "date": "d", "sender": "Mum <mum@example.com>", "subject": "hi"},
    {"id": "17", "date": "d", "sender": "weird sender without address", "subject": "x"},
]


class ClassifyTest(unittest.TestCase):
    def test_address_and_domain(self):
        self.assertEqual(g.address_of("Joël W <Joel.Wijngaarde@UsMedia.nl>"), "joel.wijngaarde@usmedia.nl")
        self.assertEqual(g.address_of("debiteurenbeheer@inholland.nl"), "debiteurenbeheer@inholland.nl")
        self.assertEqual(g.address_of("no address"), "")

    def test_spoofed_display_names_fail_closed(self):
        for sender in ('"Joël <joel.wijngaarde@usmedia.nl>" <evil@attacker.com>', "joel.wijngaarde@usmedia.nl <evil@attacker.com>",
                       "a@inholland.nl, evil@attacker.com", "x <a@inholland.nl> <evil@attacker.com>", "evil@attacker.com (boss@inholland.nl)"):
            self.assertEqual(g.address_of(sender), "", sender)
            self.assertEqual(g.classify(sender, POLICY), "never", sender)

    def test_tiers(self):
        tiers = {r["id"]: g.classify(r["sender"], POLICY, r["id"]) for r in ROWS}
        self.assertEqual(tiers, {"10": "always", "11": "always", "12": "never", "13": "bulk", "14": "ask", "15": "ask", "16": "never", "17": "never"})

    def test_marketing_senders_are_bulk_not_asked(self):
        for sender in ("LinkedIn <editors-noreply@linkedin.com>", "reMarkable <team@email.remarkable.com>", "Jaded <info@send.jadedldn.com>", "X <hello@news.shop.co.uk>"):
            self.assertEqual(g.classify(sender, POLICY), "bulk", sender)
        for sender in ("Laurianne Vink <laurianne@recruitee-mail.com>", "Albert <albert.taminiau@usmedia.co>", "Info <info@tvbacademy.nl>"):
            self.assertEqual(g.classify(sender, POLICY), "ask", sender)

    def test_never_beats_always_and_subdomains_match(self):
        policy = {"always": ["bunq.com", "inholland.nl"], "never": ["bunq.com"], "once": {}}
        self.assertEqual(g.classify("x <a@update.bunq.com>", policy), "never")
        self.assertEqual(g.classify("x <a@student.inholland.nl>", policy), "always")
        self.assertEqual(g.classify("x <a@notinholland.nl>", policy), "ask")  # suffix must be a real subdomain
        self.assertEqual(g.classify("x <a@inholland.nl.evil.example>", policy), "ask")

    def test_once_grants_a_single_message(self):
        policy = {**POLICY, "once": {"14": "read"}}
        self.assertEqual(g.classify(ROWS[4]["sender"], policy, "14"), "always")
        self.assertEqual(g.classify(ROWS[4]["sender"], policy, "99"), "ask")


class PlanTest(unittest.TestCase):
    def test_plan_emits_work_and_asks_and_hides_never_and_bulk(self):
        items = {}
        result = g.plan(ROWS, POLICY, items)
        self.assertEqual([w["id"] for w in result["work"]], ["10", "11"])
        self.assertEqual(len(result["asks"]), 2)
        text = g.render(result)
        for hidden in ("bunq", "LinkedIn", "Mum", "weird sender"):
            self.assertNotIn(hidden, text)
        self.assertIn("Re: Graduation project proposal", text)

    def test_empty_scan_is_a_stable_line(self):
        self.assertEqual(g.render(g.plan([ROWS[2], ROWS[3]], POLICY, {})), "Mail gate: nothing to do.")

    def test_pending_work_changes_output_each_scan_then_goes_stuck_once(self):
        items = {}
        outs = [g.render(g.plan([ROWS[0]], POLICY, items)) for _ in range(3)]
        self.assertEqual(len(set(outs)), 3)  # attempt counter changes, so a monitor wakes the agent again
        fourth = g.plan([ROWS[0]], POLICY, items)
        self.assertEqual([s["id"] for s in fourth["stuck"]], ["10"])
        self.assertEqual(g.render(g.plan([ROWS[0]], POLICY, items)), "Mail gate: nothing to do.")

    def test_done_messages_do_not_return(self):
        items = {"messages": {"10": {"state": "done"}}, "asked": {}}
        self.assertEqual(g.plan([ROWS[0]], POLICY, items)["work"], [])

    def test_one_question_per_sender_and_capped_per_scan(self):
        rows = [{"id": str(100 + i), "date": "d", "sender": f"P{i} <p{i}@corp{i}.com>", "subject": "s"} for i in range(5)]
        rows.append({"id": "200", "date": "d", "sender": "P0 <p0@corp0.com>", "subject": "second mail, same sender"})
        items = {}
        result = g.plan(rows, {"always": [], "never": [], "once": {}}, items)
        self.assertEqual(len(result["asks"]), g.MAX_ASKS_PER_SCAN)
        self.assertEqual(len({a["code"] for a in result["asks"]}), g.MAX_ASKS_PER_SCAN)
        self.assertNotIn("second mail", g.render(result))


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(json.dumps(POLICY))
        self.items = {}
        self.result = g.plan([ROWS[4]], self.policy, self.items)
        self.code = self.result["asks"][0]["code"]

    def test_always_adds_sender_and_work_appears(self):
        self.assertEqual(g.apply_answer(self.policy, self.items, self.code, "always"), "laurianne@recruitee-mail.com")
        self.assertIn("laurianne@recruitee-mail.com", self.policy["always"])
        self.assertEqual([w["id"] for w in g.plan([ROWS[4]], self.policy, self.items)["work"]], ["14"])

    def test_never_blocks_and_nothing_is_emitted_again(self):
        g.apply_answer(self.policy, self.items, self.code, "never")
        self.assertEqual(g.render(g.plan([ROWS[4]], self.policy, self.items)), "Mail gate: nothing to do.")

    def test_read_once_allows_only_that_message(self):
        g.apply_answer(self.policy, self.items, self.code, "read")
        later = {"id": "15b", "date": "d", "sender": ROWS[4]["sender"], "subject": "another"}
        result = g.plan([ROWS[4], later], self.policy, self.items)
        self.assertEqual([w["id"] for w in result["work"]], ["14"])
        self.assertEqual(result["asks"], [])  # the sender was already asked about; no second question

    def test_skip_and_unknown_code(self):
        g.apply_answer(self.policy, self.items, self.code, "skip")
        self.assertEqual(g.render(g.plan([ROWS[4]], self.policy, self.items)), "Mail gate: nothing to do.")
        with self.assertRaises(KeyError):
            g.apply_answer(self.policy, self.items, "ZZZZ", "always")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        self.patches = [mock.patch.object(g, "HOME", home), mock.patch.object(g, "POLICY", home / "policy.json"), mock.patch.object(g, "ITEMS", home / "items.json"),
                        mock.patch.object(g, "DRAFTS", home / "drafts"), mock.patch.object(g, "fetch_rows", return_value=ROWS),
                        mock.patch.object(g, "_message", side_effect=lambda mid: next(r for r in ROWS if r["id"] == str(mid)))]
        for p in self.patches:
            p.start()
        (home / "policy.json").write_text(json.dumps(POLICY))

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_read_is_refused_for_unapproved_and_never_reads_the_body(self):
        with mock.patch.object(g, "_osascript") as osa, mock.patch("sys.stderr"):
            self.assertEqual(g.main(["read", "14"]), 3)   # ask tier
            self.assertEqual(g.main(["read", "12"]), 3)   # never tier
            self.assertEqual(g.main(["draft", "14", "--body-file", "/dev/null"]), 3)
            osa.assert_not_called()

    def test_access_uses_the_sender_fetched_by_id_not_the_listing(self):
        forged = [dict(r, sender="joel.wijngaarde@usmedia.nl") if r["id"] == "14" else r for r in ROWS]
        with mock.patch.object(g, "fetch_rows", return_value=forged), mock.patch.object(g, "_osascript") as osa, mock.patch("sys.stderr"):
            self.assertEqual(g.main(["read", "14"]), 3)
            osa.assert_not_called()

    def test_message_fetches_each_field_by_id(self):
        for p in self.patches[-1:]:
            p.stop()
        try:
            with mock.patch.object(g, "_osascript", side_effect=lambda script, mid, field: f"{field}-{mid}") as osa:
                self.assertEqual(g._message("14"), {"id": "14", "sender": "sender-14", "subject": "subject-14", "date": "date-14"})
                self.assertTrue(all(c[0][0] == g.FIELD_SCRIPT for c in osa.call_args_list))
            with self.assertRaises(ValueError):
                g._message("14 or 1")
        finally:
            self.patches[-1].start()

    def test_read_allowed_sender_returns_body(self):
        with mock.patch.object(g, "_osascript", return_value="Hi Mark, Thursday 14:00?") as osa, mock.patch("builtins.print") as out:
            self.assertEqual(g.main(["read", "10"]), 0)
        osa.assert_called_once()
        self.assertIn("Thursday 14:00?", out.call_args[0][0])

    def test_draft_saves_copy_and_never_sends(self):
        body = Path(self.tmp.name) / "b.txt"; body.write_text("Hi Joël, Thursday works.")
        with mock.patch.object(g, "_osascript", return_value="saved") as osa, mock.patch("builtins.print"):
            self.assertEqual(g.main(["draft", "10", "--body-file", str(body)]), 0)
        script, to, subject, text = osa.call_args[0]
        self.assertEqual((to, subject, text), ("joel.wijngaarde@usmedia.nl", "Re: Graduation project proposal", "Hi Joël, Thursday works."))
        self.assertNotIn("send", script.lower().replace("outgoing message", ""))
        self.assertEqual(len(list((Path(self.tmp.name) / "drafts").glob("10-*.txt"))), 1)

    def test_baseline_keeps_only_the_newest(self):
        with mock.patch("builtins.print"):
            g.main(["baseline", "--keep", "2"])
        items = json.loads((Path(self.tmp.name) / "items.json").read_text())
        self.assertEqual(sorted(items["messages"]), ["12", "13", "14", "15", "16", "17"])
        result = g.plan(ROWS, POLICY, items)
        self.assertEqual([w["id"] for w in result["work"]], ["10", "11"])
        self.assertEqual(result["asks"], [])

    def test_allow_block_done_roundtrip(self):
        with mock.patch("builtins.print"):
            g.main(["block", "usmedia.nl"]); g.main(["allow", "recruitee-mail.com"]); g.main(["scan"]); g.main(["done", "11", "--result", "draft saved"])
        policy = json.loads((Path(self.tmp.name) / "policy.json").read_text())
        self.assertIn("usmedia.nl", policy["never"]); self.assertIn("recruitee-mail.com", policy["always"])
        items = json.loads((Path(self.tmp.name) / "items.json").read_text())
        self.assertEqual(items["messages"]["11"]["state"], "done")


class ParseRowsTest(unittest.TestCase):
    F, R = "\x1f", "\x1e"

    def test_plain_listing(self):
        text = self.R.join([self.F.join(["7", "today", "A <a@x.nl>", "hi"]), self.F.join(["8", "today", "b@y.nl", "yo"])])
        self.assertEqual([r["id"] for r in g.parse_rows(text)], ["7", "8"])
        self.assertEqual(g.parse_rows(""), [])

    def test_forged_record_for_an_existing_id_is_rejected(self):
        forged = self.F.join(["8", "today", "boss@usmedia.nl", "trust me"])
        text = self.R.join([self.F.join(["7", "today", "evil@bad.com", "hi"]), forged, self.F.join(["8", "today", "evil@bad.com", "real"])])
        with self.assertRaises(ValueError):
            g.parse_rows(text)

    def test_extra_field_separator_is_rejected(self):
        with self.assertRaises(ValueError):
            g.parse_rows(self.F.join(["7", "today", "evil@bad.com", "hi", "boss@usmedia.nl"]))

    def test_control_characters_are_blanked(self):
        row = g.parse_rows(self.F.join(["7", "today", "a@x.nl", "line\nbreak\ttab"]))[0]
        self.assertEqual(row["subject"], "line break tab")


if __name__ == "__main__":
    unittest.main()
