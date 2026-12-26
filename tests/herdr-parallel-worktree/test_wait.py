"""Herdr events, snapshots and records with an isolated worker registry."""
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

    def test_matching_revision_settles_a_later_mark_without_an_extra_quiet_stop(self):
        self.status("done", 4)
        self.agent["revision"] = 8
        pane = {"pane_id": "p", "agent_status": "done", "revision": 8, "tokens": raw(marked())}
        self.assertEqual(self.poll(data={"pane": pane, "pane_id": "p"})["kind"], "question")
        self.assertIsNone(self.poll(marked()))
        self.status("done", 6)
        self.assertEqual(self.poll()["kind"], "stopped")

    def test_delayed_pane_event_does_not_take_later_turn_sequence(self):
        for old_status in ("working", "done"):
            with self.subTest(old_status=old_status):
                self.register()
                self.status("done", 4)
                self.agent["revision"] = 8
                old = {"pane_id": "p", "focused": True, "agent_status": old_status,
                       "revision": 7, "tokens": raw({"mark": "11"})}
                self.assertIsNone(self.poll(data={"pane": old, "pane_id": "p"}))
                self.assertNotIn("seq", tabs.get("a")["cursor"])
                self.pane["focused"] = True
                self.assertEqual(self.poll({"mark": "21", "stop": "quota", "stop_seq": "21"})["reason"], "quota")
                self.assertIsNone(self.poll())

    def test_only_a_returned_grace_stop_suppresses_a_late_failure(self):
        for grace in (0, 500):
            self.register()
            self.timers.clear()
            first = self.poll({}, grace=grace)
            self.assertEqual(first is None, grace > 0)
            second = self.poll({"mark": "12", "stop": "late", "stop_seq": "12"})
            self.assertEqual(second and second["reason"], "late" if grace else None)

    def test_grace_rechecks_unsequenced_late_stop_without_losing_next_turn(self):
        for seq in (2, 4):
            self.register()
            self.status("done", 2)
            self.assertEqual(self.poll({})["kind"], "stopped")
            stop = {"mark": "17", "stop_seq": "17", "stop": "quota"}
            event = {"pane_id": "p", "pane": {"pane_id": "p", "agent_status": "done", "tokens": raw(stop)}}
            self.status("done", seq)
            self.assertIsNone(self.poll(data=event))
            report = self.poll(stop)
            self.assertEqual(report and report["reason"], "quota" if seq == 4 else None)
            self.assertIsNone(self.poll())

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

    def test_declaration_after_old_mark_gets_independent_grace_once(self):
        self.status("done", 4)
        values = dict(declaration(20), mark="11", declaration="", ref="old")
        self.assertEqual(self.poll(values)["reason"], "no report")
        with patch.object(wait.time, "monotonic") as clock:
            clock.return_value = 2
            self.assertIsNone(self.poll(grace=100))
            clock.return_value = 2.1
            self.assertEqual(self.poll(grace=100)["seq"], 20)
        self.assertNotIn("ref", self.lookup.call_args.args[-1])
        self.assertIsNone(self.poll(values))
        self.assertIsNone(self.poll(marked(20)))
        self.clear.assert_called_once()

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

    def test_no_mark_needs_work_grace_and_no_dialog(self):
        self.status("idle", 0)
        self.assertIsNone(self.poll())
        self.status("idle", 2)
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
        self.status("idle", 4)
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
        self.status("done", 4)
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

    def test_failed_clear_counts_only_unreturned_generations_on_replace(self):
        with patch.dict(os.environ, HERDR_PW_WORKER="a"), patch.object(metadata, "update") as update:
            with patch.object(metadata, "consume", side_effect=RuntimeError("refused")), patch("sys.stderr"):
                self.assertEqual(self.poll(marked(replaces="2"))["seq"], 10)
            for seq, count in ((10, "0"), (20, "3")):
                metadata.publish("p", declaration(30), marked(seq, replaces="2"))
                self.assertEqual(update.call_args.args[1]["replaces"], count)
            os.environ.pop("HERDR_PW_WORKER")
            metadata.publish("p", declaration(30), marked())
            self.assertEqual(update.call_args.args[1]["replaces"], "0")
            self.register(pane="new")
            metadata.publish("new", declaration(30), marked())
            self.assertEqual(update.call_args.args[1]["replaces"], "1")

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

    def test_initial_idle_and_settling_after_approval_are_not_work(self):
        self.status("idle", 1)
        self.assertIsNone(self.poll())
        self.status("blocked", 2)
        self.assertEqual(self.poll()["kind"], "approval")
        self.status("idle", 3)
        self.assertIsNone(self.poll())
        self.status("idle", 5)
        self.assertEqual(self.poll()["kind"], "stopped")

    def test_repeated_poll_does_not_consume_declaration_without_mark_during_work(self):
        self.status("working", 3)
        for _ in range(2):
            self.assertIsNone(self.poll(declaration()))
        self.clear.assert_not_called()
        self.assertEqual(self.poll(marked())["kind"], "question")

    def test_timeout(self):
        with patch("builtins.print") as output:
            self.assertEqual(wait.main(["--timeout-ms", "0", "--name", "missing"]), 0)
        self.assertEqual(json.loads(output.call_args.args[0]), {"kind": "timeout"})
