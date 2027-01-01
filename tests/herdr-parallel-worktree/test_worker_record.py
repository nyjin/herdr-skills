"""Worker launch records and per-pane delivery positions."""
import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import fake_herdr
from fake_herdr_state import pane_event, worker_state
from pure_support import worker_record
from skill_paths import SCRIPT, SKILL_DIR

# isort: split
from hpw.state import locks, metadata


class WorkerRecordTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = fake_herdr.install(os.path.join(folder.name, "bin"))
        env = {k: v for k, v in os.environ.items() if k.startswith("UV_")}
        env.update(PATH=path + os.pathsep + os.environ["PATH"], TMPDIR=folder.name, FAKE_HERDR_DIR=folder.name)
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = Path(folder.name, "state.json")
        self.record = worker_record("w", mode="dir", agent="codex", pane_id="w:p1", tab_id="w:t1",
                                    workspace_id="w", cwd="/d", agent_status="idle", orchestrator_pane="o")
        self.raw = self.record["tokens"]
        self.state.write_text(json.dumps(worker_state([self.record])))

    def test_record(self):
        self.assertEqual(metadata.worker(self.record), {
            "name": "w", "mode": "dir", "agent": "codex", "model": None, "effort": None,
            "pane": "w:p1", "tab": "w:t1", "workspace": "w", "home": "/d", "orchestrator_pane": "o",
            "cursor": {}, "tokens": {}, "agent_status": "idle", "focused": False, "running": True})
        ended = metadata.worker(dict(self.record, agent=None, agent_status=None))
        self.assertFalse(ended["running"])
        self.assertEqual(ended["agent"], "codex")
        self.assertIsNone(metadata.worker({}))
        self.assertIsNone(metadata.worker({"tokens": dict(self.raw, hpw_launch="dir codex -")}))

    def test_duplicate_name_follows_running_agent(self):
        for order in (("a", "b"), ("b", "a")):
            panes = {p: {"agent": "codex" if p == "a" else None, "tokens": self.raw} for p in order}
            self.state.write_text(json.dumps({"panes": panes}))
            self.assertEqual(metadata.live()["w"]["pane"], "a")

    def test_running_worker_wins_over_an_unknown_shell(self):
        for order in (("a", "b"), ("b", "a")):
            panes = {p: {"tokens": self.raw, "agent_status": "unknown"} for p in order}
            panes["a"]["agent"] = "codex"
            self.state.write_text(json.dumps({"panes": panes}))
            self.assertEqual(metadata.live()["w"]["pane"], "a")

    def test_second_writer_loses_the_cursor(self):
        first, second = metadata.live()["w"], metadata.live()["w"]
        self.assertTrue(metadata.save_cursor(first, {"seq": 5}))
        self.assertFalse(metadata.save_cursor(second, {"seq": 5}))

    def test_cursor_ignores_unknown_fields_on_save(self):
        for value in ("s4", "s4;zz;q1"):
            with self.subTest(value=value):
                self.raw["hpw_cursor"] = value
                self.state.write_text(json.dumps(worker_state([self.record])))
                tab = metadata.live()["w"]
                self.assertEqual(tab["cursor"], {"seq": 4})
                self.assertTrue(metadata.save_cursor(tab, {"seq": 5}))
                self.assertFalse(metadata.save_cursor(tab, {"seq": 6}))

    def test_running_requires_an_agent_even_for_unknown_status(self):
        for running in (True, False):
            pane = dict(self.record, agent_status="unknown")
            if not running:
                del pane["agent"]
            self.assertEqual(metadata.worker(pane)["running"], running)

    def test_shell_matches_herdr_pane_list_and_get(self):
        for agent in ("codex", None):
            self.state.write_text(json.dumps({"panes": {"w:p1": {"agent": agent} if agent else {}}}))
            listed = metadata.herdr_cli.call("pane", "list")[0]["panes"][0]
            fetched = metadata.herdr_cli.call("pane", "get", "w:p1")[0]["pane"]
            for pane in (listed, fetched):
                with self.subTest(pane=pane):
                    if agent:
                        self.assertEqual(pane["agent"], agent)
                    else:
                        self.assertNotIn("agent", pane)
                        self.assertEqual(pane.get("agent_status"), "unknown")

    def test_shell_matches_herdr_pane_updated(self):
        state = {"panes": {"w:p1": {}}}
        update = pane_event(state, "pane_updated", "w:p1")
        pane = update["data"]["pane"]
        self.assertNotIn("agent", pane)
        self.assertEqual(pane["agent_status"], "unknown")
        for kind in ("pane_closed", "pane_exited"):
            self.assertEqual(pane_event(state, kind, "w:p1")["data"],
                             {"type": kind, "pane_id": "w:p1", "workspace_id": "w"})

    def test_cursor_round_trip(self):
        for cursor, text in (({}, ""), ({"mark": 12, "declared": 9, "seq": 4, "settled": 0, "seen": True}, "m12;d9;s4;t0;n1"),
                             ({"seq": 4, "seen": True, "gone": True}, "s4;n1;g1")):
            self.assertEqual(metadata.encode_cursor(cursor), text)
            self.assertEqual(metadata.decode_cursor(text), cursor)
        self.assertEqual(metadata.decode_cursor("s4;zz;q1"), {"seq": 4})

    def test_most_tokens_on_one_pane(self):
        names = ({metadata.key(f) for f in metadata.FACTS} | set(metadata.WORKER_TOKENS)
                 | {metadata.key(f, seq) for f in metadata.PENDING for seq in ("1", "2")})
        self.assertEqual(len(names), 28)            # herdr 0.9.5 holds 32

    def test_longest_cursor_fits_a_token(self):     # herdr cuts a value at 80 characters without an error
        big = 10 ** 15
        self.assertLessEqual(len(metadata.encode_cursor(
            {"mark": big, "declared": big, "seq": 10 ** 6, "settled": 10 ** 6, "seen": True, "gone": True})), 80)

    def wait(self, **env):
        script = Path(SKILL_DIR, "scripts", "wait.py")
        return subprocess.run([*SCRIPT, script, "--name", "w", "--timeout-ms", "0"],
                              capture_output=True, text=True, check=False, env=dict(os.environ, **env))

    def test_gone_once_in_two_processes(self):
        self.raw["hpw_cursor"] = "n1"
        self.state.write_text(json.dumps({"panes": {"w:p1": dict(self.record, agent=None, agent_status=None)}}))
        for expected in ("gone", "timeout"):
            result = self.wait(FAKE_HERDR_AGENTS="[]")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["kind"], expected)

    def test_two_wait_commands_see_one_report(self):
        self.raw.update(hpw_9_kind="result", hpw_9_seq="9", hpw_mark="10", hpw_declaration="9")
        self.state.write_text(json.dumps(worker_state([self.record])))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.wait(FAKE_HERDR_AGENTS=json.dumps([self.record])), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertCountEqual([json.loads(r.stdout)["kind"] for r in results], ["result", "timeout"])

    def test_lock_in_missing_folder(self):
        self.raw.update(hpw_9_kind="result", hpw_9_seq="9", hpw_mark="10", hpw_declaration="9")
        self.state.write_text(json.dumps(worker_state([self.record])))
        result = self.wait(TMPDIR=str(self.state.parent / "missing"), FAKE_HERDR_AGENTS=json.dumps([self.record]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["kind"], "result")

    def test_lock_failure_is_an_error(self):
        self.raw.update(hpw_9_kind="result", hpw_9_seq="9", hpw_mark="10", hpw_declaration="9")
        self.state.write_text(json.dumps(worker_state([self.record])))
        for kind, name in (("turn", "w"), ("cursor", "w_p1")):
            path = Path(locks.lock_path(kind, name))
            path.mkdir()
            result = self.wait(FAKE_HERDR_AGENTS=json.dumps([self.record]))
            self.assertEqual(result.returncode, 1)
            self.assertIn(str(path), result.stderr)
            path.rmdir()
