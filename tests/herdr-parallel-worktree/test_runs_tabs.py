"""Scan the caller's running tabs with the same herdr as worktree scans."""
import json
import os

import runs_fixture


class TabScanTest(runs_fixture.RunsCase):
    def setUp(self):
        super().setUp()
        self.env["HERDR_PANE_ID"] = "caller"
        self.records = {}
        self.agents = []

    def record(self, name, mode="dir", home=None, caller="caller", status="idle", focused=False, tokens=None):
        index = len(self.records)
        pane, tab = f"w2:p{index}", f"w2:t{index}"
        home = home or os.path.join(self.tmp, name)
        self.records[name] = {"name": name, "mode": mode, "home": home, "orchestrator_pane": caller,
                              "pane": pane, "tab": tab, "agent": "codex"}
        self.tabs.append({"tab_id": tab, "cwd": home, "label": name, "focused": focused, "tokens": tokens or {},
                          "agent_status": status})
        self.agents.append({"name": name, "tab_id": tab, "pane_id": pane, "agent_status": status,
                            "agent": "codex", "cwd": home})
        folder = os.path.join(self.data, "herdr-parallel-worktree")
        os.makedirs(folder, exist_ok=True)
        self.write(folder, "agents.json", json.dumps(self.records))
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
        self.tabs.append(dict(self.tabs[0], tab_id="w2:t9", focused=True))
        [entry] = self.scan(AGENTS=json.dumps(self.agents))["tab_workers"]
        self.assertEqual(entry["tab"], "w2:t9")
        self.assertTrue(entry["focused"])
        self.assertEqual(entry["close_command"], "herdr tab close w2:t9")

    def test_named_owner_reads_only_its_group(self):
        home = self.record("folder")
        self.record("reader", "tab-of", home)
        self.record("busy", "tab-of", home, status="working")
        self.record("other")
        self.agents[1]["tab_id"] = "w2:t9"
        self.tabs.append(dict(self.tabs[1], tab_id="w2:t9"))
        out = self.scan("--all", "--name", "folder", AGENTS=json.dumps(self.agents))
        self.assertEqual(set(out), {"workers", "tab_workers"})
        [owner] = out["tab_workers"]
        self.assertEqual(owner["close_command"], "herdr tab close w2:t0 && herdr tab close w2:t9")
        self.assertEqual([c[2] for c in self.called("pane", "get")], ["w2:p0", "w2:p1", "w2:p2"])

    def test_named_alias_returns_both_lists(self):
        wt = self.worker("owner", mtime=1)
        self.brief("review", wt, "owner", mtime=2)
        self.record("review", "tab-of", wt)
        out = self.scan("--root", self.repo, "--name", "review")
        self.assertEqual([e["name"] for e in out["workers"]], ["owner"])
        self.assertEqual([e["name"] for e in out["tab_workers"]], ["review"])
        self.assertEqual(self.scan("--all", "--name", "missing"), {"workers": [], "tab_workers": []})
