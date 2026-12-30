"""Herdr events, snapshots and records with an isolated worker registry."""
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import metadata
import tabs
import wait


def declaration(seq=10, **fields):
    return dict(kind="question", seq=str(seq), **fields)


def marked(seq=10, **fields):
    return declaration(seq, mark=str(seq+1), declaration=str(seq), reply_ref="uuid", **fields)


def raw(values):
    return {metadata.key(k, metadata.sequence(values)): v for k, v in values.items()}


class WaitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"HERDR_SKILLS_DATA_HOME": tmp.name, "HERDR_PANE_ID": "owner", "HOME": tmp.name}
        self.use(patch.dict(os.environ, env, clear=True))
        self.register()
        self.agent = {"pane_id": "p", "name": "a", "agent_status": "done", "state_change_seq": 2}
        self.pane = {"agent_status": "done", "tokens": {}}
        self.command = self.use(patch.object(wait.herdr_cli, "call", side_effect=self.herdr))
        self.screen = self.use(patch.object(wait.herdr_cli, "pane_text", return_value="Ready"))
        self.read = self.use(patch.object(metadata, "pane", side_effect=lambda _: self.pane))
        self.clear = self.use(patch.object(metadata, "consume"))
        self.lookup = self.use(patch.object(wait.replies, "lookup", return_value={"reply": "answer"}))
        self.timers = {}

    def use(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def register(self, name="a", pane="p", owner="owner"):
        tabs.record({"name": name, "agent": "claude", "pane": pane, "orchestrator_pane": owner})

    def herdr(self, *args):
        if args[:2] == ("agent", "get"):
            return ({"agent": self.agent}, None) if self.agent else (None, "agent_not_found")
        self.assertEqual(args, ("agent", "list"))
        return {"agents": []}, None

    def poll(self, tokens=None, grace=0, names=None, data=None):
        if tokens is not None:
            self.pane["tokens"] = tokens
        return wait.poll(wait.watched(names), self.timers, grace, data)

    def status(self, status, seq):
        self.agent.update(agent_status=status, state_change_seq=seq)
        self.pane.update(agent_status=status)

    def test_mark_uses_settled_agent_despite_working_event(self):
        self.status("working", 1)
        pane = dict(self.pane, pane_id="p", tokens=raw(marked()))
        self.status("done", 2)
        self.assertEqual(self.poll(data={"pane": pane, "pane_id": "p"})["kind"], "question")
        self.status("idle", 3)
        with patch.object(wait.time, "monotonic") as clock:
            clock.return_value = 1
            self.assertIsNone(self.poll(grace=500))
            clock.return_value = 1.5
            self.assertEqual(self.poll(grace=500)["kind"], "stopped")
            self.assertIsNone(self.poll())

    def test_mark_leaves_blocked_agent_approval_despite_working_event(self):
        self.status("blocked", 2)
        pane = {"pane_id": "p", "agent_status": "working", "tokens": raw(marked())}
        self.assertEqual(self.poll(data={"pane": pane, "pane_id": "p"})["kind"], "question")
        self.assertEqual(self.poll()["kind"], "approval")

    def test_one_snapshot_mark_before_done_survives_restart(self):
        self.status("working", 1)
        pane = {"pane_id": "p", "agent_status": "working", "tokens": raw(marked(file="out", replaces="2"))}
        out = self.poll(data={"pane": pane, "pane_id": "p"})
        self.assertEqual((out["kind"], out["seq"], out["file"], out["replaces"]), ("question", 10, "out", 2))
        self.assertEqual(self.lookup.call_args.args[-1]["ref"], "uuid")
        self.read.assert_not_called()
        self.status("done", 2)
        self.assertIsNone(self.poll(marked()))
        self.assertEqual(self.clear.call_count, 1)

    def test_stop_alone_and_with_declaration(self):
        stop = {"stop": "limit", "stop_seq": "11", "mark": "11", "ref": "turn"}
        out = self.poll(stop)
        self.assertEqual((out["kind"], out["reason"], out["seq"]), ("stopped", "limit", 11))
        self.status("done", 4)
        out = self.poll(marked(20, stop="error", stop_seq="21"))
        self.assertEqual((out["kind"], out["reason"]), ("question", "error"))

    def test_pending_question_then_separate_stop_each_once(self):
        question = marked()
        failure = {"stop": "quota", "stop_seq": "22", "mark": "22", "reply_ref": "error", "declaration": ""}
        for values in (dict(raw(question), **raw(failure)), dict(raw(failure), **raw(question))):
            self.register()
            values.update(raw(failure))
            first = self.poll(metadata.decode(values))
            self.assertEqual((first["kind"], first["reason"]), ("question", None))
            self.assertEqual(self.lookup.call_args.args[-1]["ref"], "uuid")
            self.assertNotIn("stop", self.clear.call_args.args[-1])
            second = self.poll()
            self.assertEqual((second["kind"], second["reason"]), ("stopped", "quota"))
            self.assertEqual(self.lookup.call_args.args[-1]["ref"], "error")
            self.assertIsNone(self.poll())

    def test_mark_names_only_its_declaration(self):
        out = self.poll(dict(declaration(20), mark="11", declaration="10"))
        self.assertEqual(out["reason"], "no report")
        self.clear.assert_not_called()
        self.assertEqual(self.poll(marked(20))["seq"], 20)

    def test_viewing_and_background_withhold_only_undeclared_turns(self):
        stop = {"stop": "quota", "stop_seq": "11", "mark": "11"}
        for focused, background in ((False, False), (True, False), (False, True), (True, True)):
            for facts, kind in ((marked(), "question"), (stop, "stopped"), ({"mark": "11"}, None)):
                with self.subTest(focused=focused, background=background, facts=facts):
                    self.register()
                    self.clear.reset_mock()
                    self.status("working", 1)
                    self.pane["focused"] = focused
                    tokens = facts.copy()
                    if background:
                        tokens["background"] = "1"
                    out = self.poll(tokens)
                    if kind:
                        self.assertEqual(out["kind"], kind)
                        self.assertEqual(out["reason"], facts.get("stop"))
                        self.clear.assert_called_once()
                    elif focused or background:
                        self.assertIsNone(out)
                        self.clear.assert_not_called()
                    else:
                        self.assertEqual(out["reason"], "no report")
                    cursor = tabs.get("a")["cursor"]
                    self.assertEqual((cursor["mark"], cursor["seq"]), (11, 1))
                    self.pane["focused"] = False
                    self.status("done", 2)
                    self.assertIsNone(self.poll(facts))

    def test_first_idle_needs_grace_and_no_dialog(self):
        self.status("idle", 0)
        with patch.object(wait.dialogs, "open_dialog", return_value=True):
            self.assertIsNone(self.poll())
        with patch.object(wait.time, "monotonic", return_value=1):
            self.assertIsNone(self.poll(grace=500))
        with patch.object(wait.time, "monotonic", return_value=1.499):
            self.assertIsNone(self.poll(grace=500))
        with patch.object(wait.time, "monotonic", return_value=1.5):
            self.assertEqual(self.poll(grace=500)["reason"], "report hooks are not live")
        self.assertIsNone(self.poll({"mark": "11", "stop": "late", "stop_seq": "11"}))
        self.assertEqual(self.poll(marked(20))["kind"], "question")

    def test_grace_latest_and_new_quiet_turn_between_calls(self):
        self.assertEqual(self.poll(declaration())["kind"], "question")
        self.assertNotIn("ref", self.lookup.call_args.args[-1])
        self.assertIsNone(self.poll(marked()))
        self.status("idle", 3)
        self.assertEqual(self.poll({"hpw_live": "live"})["reason"], "no report")
        self.assertIsNone(self.poll())

    def test_grace_declaration_needs_settlement_but_ignores_viewing_and_dialogs(self):
        for focused, dialog in ((True, False), (False, True), (True, True)):
            with self.subTest(focused=focused, dialog=dialog), patch.object(wait.dialogs, "open_dialog", return_value=dialog):
                self.register()
                self.status("working", 1)
                self.pane["focused"] = focused
                self.assertIsNone(self.poll(declaration()))
                self.status("done", 2)
                with patch.object(wait.time, "monotonic") as clock:
                    clock.return_value = 1
                    self.assertIsNone(self.poll(grace=500))
                    clock.return_value = 1.5
                    self.assertEqual(self.poll(grace=500)["kind"], "question")
                self.assertIsNone(self.poll())

    def test_background_fact_from_an_earlier_mark_does_not_hide_an_unmarked_turn(self):
        self.assertIsNone(self.poll({"mark": "11", "background": "1"}))
        self.status("done", 3)
        self.assertEqual(self.poll(dict(declaration(20), background="1", mark="11"))["seq"], 20)
        self.status("done", 6)
        self.assertEqual(self.poll({"mark": "11", "background": "1"})["kind"], "stopped")

    def test_grace_stop_resumes_after_viewing_or_dialog(self):
        for focused, dialog in ((True, False), (False, True)):
            for marker in ({}, {"hpw_live": "live"}):
                with self.subTest(focused=focused, marker=marker), patch.object(wait.dialogs, "open_dialog") as opened:
                    self.register()
                    self.pane["focused"] = focused
                    opened.return_value = dialog
                    self.assertIsNone(self.poll(marker))
                    self.assertNotIn("seq", tabs.get("a")["cursor"])
                    self.pane["focused"] = False
                    opened.return_value = False
                    reason = "no report" if marker else "report hooks are not live"
                    self.assertEqual(self.poll()["reason"], reason)
                    self.assertIsNone(self.poll())

    def test_approval_once_per_sequence(self):
        for seq in (2, 4):
            self.status("blocked", seq)
            self.assertEqual(self.poll(), {"name": "a", "kind": "approval", "screen": "Ready"})
            self.assertIsNone(self.poll())

    def test_new_worker_survives_missing_name_until_detection_or_closure(self):
        live, self.agent = self.agent, {}
        self.assertIsNone(self.poll())
        self.assertIn("a", wait.watched(["a"]))
        self.agent = live
        self.status("working", 1)
        self.assertIsNone(self.poll())
        self.agent = {}
        self.assertEqual(self.poll()["kind"], "gone")
        self.register()
        with patch.object(metadata, "pane", side_effect=RuntimeError("pane_not_found")):
            self.assertEqual(self.poll()["kind"], "gone")
        self.register()
        self.agent = live
        self.assertEqual(self.poll(marked())["kind"], "question")

    def test_old_mark_leaves_current_approval_for_next_wait(self):
        self.status("blocked", 4)
        self.assertEqual(self.poll(marked())["kind"], "question")
        self.assertNotIn("seq", tabs.get("a")["cursor"])
        self.assertEqual(self.poll()["kind"], "approval")
        self.assertEqual(self.poll(marked(20, background="1"))["seq"], 20)
        self.assertIsNone(self.poll())
        self.status("blocked", 6)
        self.assertEqual(self.poll()["kind"], "approval")
        self.assertIsNone(self.poll())

    def test_report_before_exit_and_gone_once_even_if_tab_changed(self):
        self.agent = {}
        tabs.update("a", tab="closed")
        for values in (declaration(), {"stop": "error", "stop_seq": "8", "mark": "8"}):
            self.register()
            tabs.update("a", cursor={"pane": "p", "seen": True})
            self.assertEqual(self.poll(values)["kind"], values.get("kind", "stopped"))
            self.assertEqual(self.poll()["kind"], "gone")
            self.assertIsNone(self.poll())
        self.assertTrue(all(c.args[0] == "agent" for c in self.command.call_args_list))

    def test_pane_reused_or_name_rediscovered(self):
        self.command.side_effect = [(None, "agent_not_found"), ({"agents": [self.agent]}, None)]
        self.assertEqual(self.poll(marked())["kind"], "question")
        self.command.side_effect = [(None, "agent_not_found"), ({"agents": [dict(self.agent, name="b")]}, None)]
        self.assertEqual(self.poll(marked(20))["kind"], "gone")
        self.assertEqual(self.clear.call_count, 1)

    def test_transient_failures_and_overlap(self):
        with patch.object(wait.herdr_cli, "call", return_value=(None, "unavailable")):
            self.assertIsNone(self.poll(marked()))
        workers = wait.watched(None)
        with patch.object(tabs, "save", side_effect=OSError("full")):
            self.assertIsNone(self.poll())
        self.clear.assert_not_called()
        with patch.object(metadata, "consume", side_effect=RuntimeError("lost reply")), patch("sys.stderr"):
            self.assertEqual(self.poll()["kind"], "question")
        self.assertIsNone(wait.poll(workers, {}, 0))
        self.assertIsNone(self.poll())

    def test_named_scope_and_registry_replacement(self):
        self.register("b", "other", "other-owner")
        self.assertEqual(list(wait.watched(None)), ["a"])
        self.assertEqual(list(wait.watched(["b", "unknown"])), ["b"])
        with patch.object(wait, "report_for", side_effect=lambda *_: self.register(pane="new")):
            self.assertIsNone(self.poll(marked()))
        self.clear.assert_not_called()
        self.agent.update(pane_id="new")
        self.assertEqual(self.poll()["kind"], "question")

    def test_socket_protocol_and_turn_event(self):
        client, server = socket.socketpair()
        self.addCleanup(server.close)
        self.addCleanup(client.close)
        pane = {"pane_id": "p", "tokens": raw(marked())}
        for row in ({"result": {"type": "subscription_started"}}, {"event": "pane_updated", "data": {"pane": pane}}):
            server.sendall((json.dumps(row) + "\n").encode())
        with patch.dict(os.environ, HERDR_SOCKET_PATH="mock"), patch.object(wait.herdr_cli.socket, "socket") as connect:
            stream = connect.return_value.__enter__.return_value
            stream.makefile.return_value = client.makefile("rb", buffering=0)
            args = wait.argparse.Namespace(name=None, grace_ms=3000, timeout_ms=1000, poll_ms=5000)
            self.assertEqual(wait.next_event(args)["kind"], "question")
            request = json.loads(stream.sendall.call_args.args[0])
        self.assertEqual(request["method"], "events.subscribe")
        self.assertIn({"type": "pane.agent_status_changed", "pane_id": "p"}, request["params"]["subscriptions"])

    def test_retired_pane_event_drains_stop_even_when_name_is_still_visible(self):
        data = {"type": "pane_exited", "pane_id": "p"}
        stop = {"stop": "quota", "stop_seq": "7"}
        self.assertEqual(self.poll(stop, data=data)["reason"], "quota")
        self.assertEqual(self.poll(data=data)["kind"], "gone")
        self.assertIsNone(self.poll(data=data))

    def test_unrelated_event_does_not_wake_worker_or_run_commands(self):
        self.assertIsNone(self.poll(marked(), data={"pane_id": "other"}))
        self.command.assert_not_called()
        self.assertEqual(self.poll(data={"pane_id": "p"})["seq"], 10)

    def test_saved_mark_cannot_consume_a_following_declaration(self):
        def replace(_, values):
            self.assertEqual(metadata.sequence(values), "10")
            self.pane["tokens"] = marked(30)
        self.clear.side_effect = replace
        self.assertEqual(self.poll(marked())["seq"], 10)
        self.clear.side_effect = None
        self.assertEqual(self.poll()["seq"], 30)
        self.assertIsNone(self.poll())

    def test_replayed_retry_keeps_its_first_reference(self):
        self.assertEqual(self.poll(dict(marked(), mark="40", declaration="", ref="later"))["seq"], 10)
        self.assertEqual(self.lookup.call_args.args[-1]["ref"], "uuid")

    def test_missing_agent_with_failed_confirmation_retains_quiet_stop(self):
        self.command.side_effect = [(None, "agent_not_found"), (None, "transport")]
        self.assertIsNone(self.poll())
        self.command.side_effect = self.herdr
        self.assertEqual(self.poll()["kind"], "stopped")

    def test_reopened_pane_gets_a_new_grace_period(self):
        with patch.object(wait.time, "monotonic") as clock:
            clock.return_value = 1
            self.assertIsNone(self.poll(grace=500))
            clock.return_value = 1.5
            self.register(pane="new")
            self.agent.update(pane_id="new")
            self.assertIsNone(self.poll(grace=500))
            clock.return_value = 2
            self.assertEqual(self.poll(grace=500)["kind"], "stopped")

    def test_status_notification_rechecks_for_the_mark_before_grace(self):
        self.status("working", 1)
        self.assertIsNone(self.poll(declaration()))
        self.status("done", 2)
        data = {"pane_id": "p", "type": "pane_agent_status_changed", "agent_status": "done"}
        self.assertEqual(self.poll(marked(), grace=5000, data=data)["seq"], 10)
        self.assertEqual(self.lookup.call_args.args[-1]["ref"], "uuid")
        self.assertIsNone(self.poll(data=data))

    def test_working_mark_settles_once(self):
        for gap in (1, 22):
            for restart in (False, True):
                for background in (False, True):
                    with self.subTest(gap=gap, restart=restart, background=background):
                        self.register()
                        self.status("working", 1)
                        self.pane["tokens"] = {"mark": "11"}
                        if background:
                            self.pane["tokens"]["background"] = "1"
                        workers = wait.watched(None)
                        report = wait.poll(workers, {}, 0)
                        if background:
                            self.assertIsNone(report)
                        else:
                            self.assertEqual(report["kind"], "stopped")
                        self.status("done", 1 + gap)
                        if restart:
                            workers = wait.watched(None)
                        self.assertIsNone(wait.poll(workers, {}, 0))
                        self.assertIsNone(self.poll())
                        self.status("idle", 2 + gap)
                        self.assertEqual(self.poll()["kind"], "stopped")

    def after_approval(self, data=None):
        self.status("blocked", 2)
        self.assertEqual(self.poll({"hpw_live": "s"})["kind"], "approval")
        self.status("done", 24)
        self.assertIsNone(self.poll(data=data))

    def test_approval_settles_without_a_stop(self):
        self.after_approval({"type": "pane_agent_status_changed", "pane_id": "p", "agent_status": "working"})
        cursor = tabs.get("a")["cursor"]
        self.assertEqual((cursor["seq"], cursor["settled"]), (2, 24))
        self.assertIsNone(self.poll())
        self.status("idle", 25)
        self.assertEqual(self.poll()["kind"], "stopped")

    def test_declaration_after_quiet_done_gets_grace(self):
        self.after_approval()
        with patch.object(wait.time, "monotonic", return_value=1) as clock:
            self.assertIsNone(self.poll(declaration(), grace=500))
            clock.return_value = 1.5
            self.assertEqual(self.poll(grace=500)["seq"], 10)
        self.assertIsNone(self.poll())

    def test_first_mark_after_quiet_done(self):
        stop = {"stop": "usage limit", "stop_seq": "11"}
        for tokens, kind, reason in ((marked(), "question", None), ({"mark": "11"}, "stopped", "no report"),
                                     (dict(stop, mark="11"), "stopped", "usage limit")):
            with self.subTest(tokens=tokens):
                self.register()
                self.after_approval()
                out = self.poll(tokens)
                self.assertEqual((out["kind"], out["reason"]), (kind, reason))
                self.assertIsNone(self.poll())

    def test_done_between_stop_and_mark(self):
        self.status("blocked", 2)
        self.assertEqual(self.poll()["kind"], "approval")
        self.status("done", 24)
        stop = {"stop": "usage limit", "stop_seq": "11"}
        self.assertIsNone(self.poll(stop))
        self.assertEqual(self.poll(dict(stop, mark="11"))["reason"], "usage limit")
        self.assertIsNone(self.poll())

    def test_new_declaration_after_approval_survives_settling(self):
        self.status("blocked", 2)
        self.assertEqual(self.poll()["kind"], "approval")
        self.status("done", 3)
        self.assertEqual(self.poll(declaration())["seq"], 10)

    def test_new_work_after_mark_starts_its_own_grace(self):
        self.status("working", 1)
        self.assertEqual(self.poll(marked())["kind"], "question")
        self.assertIsNone(self.poll())
        self.assertEqual(tabs.get("a")["cursor"]["settled"], 0)
        self.status("working", 23)
        self.pane["agent_status"] = "done"
        self.assertIsNone(self.poll())
        self.assertNotIn("settled", tabs.get("a")["cursor"])
        self.status("done", 24)
        with patch.object(wait.time, "monotonic") as clock:
            clock.return_value = 1
            self.assertIsNone(self.poll({}, grace=500))
            clock.return_value = 1.5
            self.assertEqual(self.poll(grace=500)["kind"], "stopped")
            self.assertIsNone(self.poll())

    def test_repeated_poll_does_not_consume_declaration_without_mark_during_work(self):
        self.status("working", 3)
        for _ in range(2):
            self.assertIsNone(self.poll(declaration()))
        self.clear.assert_not_called()
        self.assertEqual(self.poll(marked())["kind"], "question")

    def test_plain_declaration(self):
        report = {"kind": "result", "name": "a", "file": "out", "replaces": 2, "reason": "limit", "reply": "  one\ntwo"}
        expected = "kind: result\nname: a\nreason: limit\nfile: out\nreplaces: 2\n\n  one\ntwo"
        self.assertEqual(wait.plain(report), expected)

    def test_plain_zero_replaces(self):
        report = {"kind": "question", "name": "a", "replaces": 0, "file": None, "reason": None, "reply": "Ready?"}
        self.assertEqual(wait.plain(report), "kind: question\nname: a\n\nReady?")

    def test_plain_missing_reply(self):
        self.assertEqual(wait.plain({"kind": "result", "name": "a", "reply": None}), "kind: result\nname: a\n\nreply: none")

    def test_plain_approval(self):
        report = {"kind": "approval", "name": "a", "screen": "Ready\n  > Yes"}
        self.assertEqual(wait.plain(report), "kind: approval\nname: a\n\nReady\n  > Yes")

    def test_plain_stopped(self):
        report = {"kind": "stopped", "name": "a", "reason": "limit", "reply": None}
        self.assertEqual(wait.plain(report), "kind: stopped\nname: a\nreason: limit")

    def test_plain_gone(self):
        self.assertEqual(wait.plain({"kind": "gone", "name": "a"}), "kind: gone\nname: a")

    def test_plain_timeout(self):
        self.assertEqual(wait.plain({"kind": "timeout"}), "kind: timeout")

    def test_output_option(self):
        report = {"kind": "question", "name": "a", "reply": "進捗?"}
        with patch.object(wait, "next_event", return_value=report), patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(wait.main([]), 0)
            self.assertEqual(out.getvalue(), '{"kind": "question", "name": "a", "reply": "進捗?"}\n')
            self.assertEqual(wait.main(["--plain"]), 0)
            self.assertTrue(out.getvalue().endswith("kind: question\nname: a\n\n進捗?\n"))

    def test_timeout(self):
        with patch("builtins.print") as output:
            self.assertEqual(wait.main(["--timeout-ms", "0", "--name", "missing"]), 0)
        self.assertEqual(json.loads(output.call_args.args[0]), {"kind": "timeout"})
