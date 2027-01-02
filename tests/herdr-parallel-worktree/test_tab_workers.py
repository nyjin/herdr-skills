"""Tab selection and cleanup from herdr facts."""
import unittest

import skill_paths  # noqa: F401
from hpw.state import metadata
from hpw.workers import tab_workers as tw
from pure_support import worker_record


def record(name, mode="dir", caller="here", home="/job", **fields):
    return metadata.worker(worker_record(name, mode=mode, orchestrator_pane=caller, agent="codex", cwd=home,
                                         pane_id=name, tab_id=name, **fields))


class TabWorkersTest(unittest.TestCase):
    def setUp(self):
        self.records = {"owner": record("owner"), "reader": record("reader", "tab-of"),
                        "busy": record("busy", "tab-of"), "other": record("other", home="/other")}

    def test_scope_and_running_pane(self):
        self.records.update(tree=record("tree", "worktree"), foreign=record("foreign", caller="there"))
        selected = tw.select(self.records, "here", None, [])
        self.assertEqual(set(selected), {"owner", "reader", "busy", "other"})
        agents = [worker_record("owner"), dict(worker_record("reader"), name=None),
                  dict(worker_record("busy"), name="replacement"), {"name": "other"}]
        self.assertEqual(list(tw.running(agents)), ["owner"])

    def test_named_reader_has_its_own_command(self):
        selected = tw.select(self.records, "here", "reader", [])
        self.assertEqual(list(selected), ["reader"])
        [entry] = tw.entries(selected, {}, "reader", [])
        self.assertEqual(entry["beside"], "owner")
        self.assertEqual(entry["close_command"], "herdr tab close reader")

    def test_cleanable_pairs_only(self):
        states = tw.select(self.records, "here", None, [])
        states["busy"]["agent_status"] = "working"
        shown = tw.entries(states, {}, None, [{"name": None, "cleanable": True}])
        self.assertEqual([e["name"] for e in shown], ["owner", "busy", "other"])
        self.assertEqual(shown[0]["close_command"], "herdr tab close owner && herdr tab close reader")
        states["owner"]["agent_status"] = "blocked"
        self.assertIn("reader", [e["name"] for e in tw.entries(states, {}, None, [])])

    def test_worktree_companion_follows_owner(self):
        worker = {"name": "tree", "names": ["tree", "reader"], "cleanable": True}
        self.assertNotIn("reader", tw.select(self.records, "here", "owner", [worker]))
        state = tw.select(self.records, "here", None, [worker])["reader"]
        self.assertEqual(tw.entries({"reader": state}, {}, None, [worker]), [])
        worker["cleanable"] = False
        [entry] = tw.entries({"reader": state}, {}, None, [worker])
        self.assertEqual(entry["beside"], "tree")

    def test_own_blockers(self):
        for status, focused, tokens, reason in (("working", False, {}, "working"), ("blocked", False, {}, "blocked"),
                                               ("idle", True, {}, "viewing"),
                                               ("idle", False, {"background": "1"}, "background"),
                                               ("idle", False, {"kind": "result", "seq": "1"}, "report"),
                                               ("idle", False, {"stop": "end", "stop_seq": "2"}, "report")):
            with self.subTest(reason=reason):
                job = record("job", agent_status=status, focused=focused)
                entry = tw.tab_entry(dict(job, tokens=tokens, beside=None), None)
                self.assertFalse(entry["cleanable"])
                self.assertIn(reason, entry["blockers"][0])
        handled = record("job", tokens={"hpw_cursor": "m2"})
        stop = {"stop": "end", "stop_seq": "2"}
        self.assertTrue(tw.tab_entry(dict(handled, tokens=stop, beside=None), None)["cleanable"])
