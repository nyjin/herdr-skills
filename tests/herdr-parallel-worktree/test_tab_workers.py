"""Tab selection and cleanup from registry and herdr facts."""
import sys
import unittest

import runs_fixture

sys.path.insert(0, runs_fixture.SCRIPTS)
import tab_workers as tw  # noqa: E402


def record(name, mode="dir", caller="here", home="/job"):
    return {"name": name, "mode": mode, "home": home, "orchestrator_pane": caller, "pane": name,
            "tab": name, "focused": False, "agent": "codex"}


class TabWorkersTest(unittest.TestCase):
    def setUp(self):
        self.records = {"owner": record("owner"), "reader": record("reader", "tab-of"),
                        "busy": record("busy", "tab-of"), "other": record("other", home="/other")}

    def test_scope_and_running_pane(self):
        self.records.update(tree=record("tree", "worktree"), foreign=record("foreign", caller="there"))
        selected = tw.select(self.records, "here", None, [])
        self.assertEqual(set(selected), {"owner", "reader", "busy", "other"})
        agents = {"owner": {"name": "owner", "tab_id": "owner"}, "reader": {"name": None},
                  "busy": {"name": "replacement"}, "other": {}}
        self.assertEqual([r["name"] for r in tw.running(selected, agents)], ["owner"])

    def test_named_reader_has_its_own_command(self):
        selected = tw.select(self.records, "here", "reader", [])
        self.assertEqual(list(selected), ["reader"])
        [entry] = tw.entries(list(selected.values()), {"reader": {}}, {}, {}, "reader", [])
        self.assertEqual(entry["beside"], "owner")
        self.assertEqual(entry["close_command"], "herdr tab close reader")

    def test_cleanable_pairs_only(self):
        states = list(tw.select(self.records, "here", None, []).values())
        agents = {"owner": {}, "reader": {}, "busy": {"agent_status": "working"}, "other": {}}
        shown = tw.entries(states, agents, {}, {}, None, [{"name": None, "cleanable": True}])
        self.assertEqual([e["name"] for e in shown], ["owner", "busy", "other"])
        self.assertEqual(shown[0]["close_command"], "herdr tab close owner && herdr tab close reader")
        agents["owner"] = {"agent_status": "blocked"}
        self.assertIn("reader", [e["name"] for e in tw.entries(states, agents, {}, {}, None, [])])

    def test_worktree_companion_follows_owner(self):
        worker = {"name": "tree", "names": ["tree", "reader"], "cleanable": True}
        self.assertNotIn("reader", tw.select(self.records, "here", "owner", [worker]))
        state = tw.select(self.records, "here", None, [worker])["reader"]
        self.assertEqual(tw.entries([state], {"reader": {}}, {}, {}, None, [worker]), [])
        worker["cleanable"] = False
        [entry] = tw.entries([state], {"reader": {}}, {}, {}, None, [worker])
        self.assertEqual(entry["beside"], "tree")

    def test_own_blockers(self):
        for status, focused, tokens, reason in (("working", False, {}, "working"), ("blocked", False, {}, "blocked"),
                                               ("idle", True, {}, "viewing"),
                                               ("idle", False, {"background": "1"}, "background"),
                                               ("idle", False, {"kind": "result", "seq": "1"}, "report"),
                                               ("idle", False, {"stop": "end", "stop_seq": "2"}, "report")):
            with self.subTest(reason=reason):
                entry = tw.tab_entry("job", record("job"), {"agent_status": status}, focused, tokens, None, None)
                self.assertFalse(entry["cleanable"])
                self.assertIn(reason, entry["blockers"][0])
        handled = dict(record("job"), cursor={"pane": "job", "mark": 2})
        stop = {"stop": "end", "stop_seq": "2"}
        self.assertTrue(tw.tab_entry("job", handled, {}, False, stop, None, None)["cleanable"])
