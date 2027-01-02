"""Scan the caller's running tabs with the same herdr as worktree scans."""
import json
import os

import runs_fixture
from pure_support import worker_record


class TabScanTest(runs_fixture.RunsCase):
    def setUp(self):
        super().setUp()
        self.env["HERDR_PANE_ID"] = "caller"
        self.agents = []

    def record(self, name, mode="dir", home=None, caller="caller", status="idle", focused=False, tokens=None):
        index = len(self.agents)
        pane, tab = f"w2:p{index}", f"w2:t{index}"
        home = home or os.path.join(self.tmp, name)
        self.agents.append(worker_record(name, pane_id=pane, tab_id=tab, mode=mode, agent="codex",
                                         orchestrator_pane=caller, agent_status=status, focused=focused,
                                         tokens=tokens or {}, cwd=home))
        self.env["AGENTS"] = json.dumps(self.agents)
        return home

    def test_scope_and_newest_titled_brief(self):
        home = self.record("job")
        self.brief("job", home, None, summary="Old", mtime=1)
        self.brief("job", home, None, summary="New", file="new.md", mtime=2)
        self.brief("job", None, None, workdir=home, summary="Title only", file="title.md", mtime=3)
        self.brief("job", home, None, title=False, file="job-followup-4.md", mtime=4)
        out = self.scan()
        self.assertNotIn("tab_workers_error", out)
        self.assertEqual(out["tab_workers"], [
            {"name": "job", "summary": "Title only", "beside": None, "home": home, "tab": "w2:t0", "agent": "codex",
             "agent_status": "idle", "focused": False, "cleanable": True, "blockers": [],
             "close_command": "herdr tab close w2:t0"}])
        self.assertEqual(len(self.called("agent", "list")), 1)

    def test_outside_herdr_and_unknown_agents(self):
        self.record("job")
        self.env.pop("HERDR_PANE_ID")
        self.assertEqual(self.scan(HERDR_DOWN="1")["tab_workers"], [])
        out = self.scan(HERDR_PANE_ID="caller", HERDR_DOWN="1")
        self.assertIsNone(out["tab_workers"])
        self.assertEqual(out["tab_workers_error"], "herdr_unavailable")

    def test_moved_worker_uses_current_tab_for_focus_and_close(self):
        self.record("job")
        self.agents[0]["tab_id"] = "w2:t9"
        self.agents[0]["focused"] = True
        [entry] = self.scan(AGENTS=json.dumps(self.agents))["tab_workers"]
        self.assertEqual(entry["tab"], "w2:t9")
        self.assertTrue(entry["focused"])
        self.assertEqual(entry["close_command"], "herdr tab close w2:t9")

    def test_named_owner_uses_one_listing_to_group_its_readers(self):
        home = self.record("folder")
        self.record("reader", "tab-of", home)
        self.record("busy", "tab-of", home, status="working")
        self.record("other")
        self.agents[1]["tab_id"] = "w2:t9"
        out = self.scan("--all", "--name", "folder", AGENTS=json.dumps(self.agents))
        self.assertEqual(set(out), {"workers", "tab_workers"})
        [owner] = out["tab_workers"]
        self.assertEqual(owner["close_command"], "herdr tab close w2:t0 && herdr tab close w2:t9")
        self.assertEqual(len(self.called("agent", "list")), 1)
        self.assertEqual(self.called("pane", "get"), [])
        self.assertEqual(self.called("tab", "get"), [])

    def test_named_alias_returns_both_lists(self):
        wt = self.worker("owner", mtime=1)
        self.brief("review", wt, "owner", mtime=2, mode="tab-of")
        self.record("review", "tab-of", wt)
        out = self.scan("--root", self.repo, "--name", "review")
        self.assertEqual([e["name"] for e in out["workers"]], ["owner"])
        self.assertEqual([e["name"] for e in out["tab_workers"]], ["review"])
        self.assertEqual(self.scan("--all", "--name", "missing"), {"workers": [], "tab_workers": []})

    def test_pending_report_and_unrelated_cursor(self):
        self.record("job", tokens={"hpw_4_kind": "result", "hpw_4_seq": "4", "hpw_cursor": "d3"})
        [entry] = self.scan()["tab_workers"]
        self.assertFalse(entry["cleanable"])
        self.assertIn("report", entry["blockers"][0])
        self.agents[0]["tokens"]["hpw_cursor"] = "d4"
        [entry] = self.scan(AGENTS=json.dumps(self.agents))["tab_workers"]
        self.assertTrue(entry["cleanable"])
