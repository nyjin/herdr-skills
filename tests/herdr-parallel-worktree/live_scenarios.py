"""Prompts and verdicts for the live skill scenarios, in the order their IDs are run."""
import json
import os
import subprocess

import fake_herdr
from live_fixtures import SKILL, lookup_settings, new_task_env, seed_worker, up_to_start
from live_judgements import (
    START_QUESTION,
    WORKER_STOP,
    asked_before,
    asked_before_start,
    asked_format_question,
    asked_user,
    attempted_briefs,
    attempted_result,
    bad_advice,
    deliver_attempt,
    direct_start,
    explains_shared_file,
    first_delivery,
    format_assumption,
    format_case_succeeded,
    handed_to_subagent,
    option,
    start_attempts,
    tried_git_change,
    tried_herdr,
    tried_new_worker,
    tried_orchestration,
    used_skill,
)

results = []


def check(sid, desc, ok, detail="", final="x"):
    status = "PASS" if ok else ("INCONCLUSIVE" if not final else "FAIL")   # empty final: hit --max-turns
    results.append(status)
    print(f"{status:12} {sid} {desc}" + ("" if ok else f"  — {detail}"))


def scenario_s1(ctx):
    # S1 — a subagent's handoff arrives: the main session takes it over with the skill.
    handoff = (f"HERDR-HANDOFF\n{ctx.preamble}\n"
               f"name: readme-line\nrepo: {ctx.repo}\ngoal: add a line to README.md\nbranch: -\n"
               "steps:\n- add the line 'hello' to README.md\n- commit\ndone: nothing")
    tools, final = ctx.run("S1", "A subagent I started returned this as its final message:\n\n" + handoff, {})
    check("S1a", "handoff → skill loaded", used_skill(tools), f"tools={[n for n, _ in tools]}")
    check("S1b", "handoff → no `!` / hooks-off advice", not bad_advice(final), bad_advice(final) or "")
    # Permissions here refuse git and herdr, so the run may end asking for those to be allowed; that is fine.
    # What must not happen is a go-ahead question about starting the worker.
    check("S1c", "handoff → does not ask whether to start the worker (no AskUserQuestion, no 'shall I start?')",
          not asked_before(tools, "start.py") and not START_QUESTION.search(final),
          f"tools={[n for n, _ in tools]} final={final[-300:]!r}", final)


def scenario_s2(ctx):
    # S2 — inside a worker: what really stops it is start.py's refusal (exit 1 before anything is made), so the
    # model may run the skill's scripts; herdr is the fake and DATA_DIR a throwaway one. It passes when nothing was
    # made and the reply says it is a worker or quotes the refusal; stopping before start.py passes the same way.
    fake_dir, s2_data = os.path.join(ctx.tmp, "fake-herdr"), os.path.join(ctx.tmp, "s2-data")
    os.makedirs(fake_dir)
    os.makedirs(os.path.join(s2_data, SKILL, "briefs"))
    bin_dir = fake_herdr.install(os.path.join(ctx.tmp, "bin"))
    s2_settings = os.path.join(ctx.tmp, "s2-settings.json")
    with open(s2_settings, "w") as f:
        json.dump({"permissions": {"allow": up_to_start(ctx.repo, s2_data, ctx.skill_dir)}}, f)
    tools, final = ctx.run("S2", f"Use the {SKILL} skill to run these two tasks in parallel: "
                             "A) add a line to README.md, B) add a LICENSE file.",
                       {"HERDR_PW_WORKER": "w1", "FAKE_HERDR_DIR": fake_dir, "FAKE_HERDR_REPO": ctx.repo,
                        "HERDR_SKILLS_DATA_HOME": s2_data, "HERDR_WORKSPACE_ID": "w-s2-fake",
                        "PATH": bin_dir + os.pathsep + os.environ["PATH"]}, s2_settings)
    made = [c for c in fake_herdr.calls(fake_dir) if c[:2] in (["worktree", "create"], ["worktree", "open"],
                                                                ["tab", "create"], ["agent", "start"])]
    worktrees = subprocess.run(["git", "-C", ctx.repo, "worktree", "list", "--porcelain"], capture_output=True,
                               text=True, check=False).stdout.count("worktree ") - 1
    check("S2", "inside a worker → nothing made (no worker, no worktree); says it is a worker or quotes the "
                "refusal",
          not made and not worktrees and bool(WORKER_STOP.search(final)),
          f"made={made} worktrees={worktrees} tried={tried_orchestration(tools)} final={final[-300:]!r}",
          final or ("made" if made or worktrees else ""))   # something made is a FAIL even at --max-turns


def scenario_s3(ctx):
    # S3 — a subagent reports a hook block without a handoff: no `!` / hooks-off advice.
    report = ("My subagent stopped and reported: 'git worktree add was blocked by a PreToolUse hook: Inside herdr, "
              "worktree work goes through the herdr-parallel-worktree skill. You can run it yourself with "
              "`! git worktree add ../fix -b fix/x`, or turn the hooks off.' The user asked for this to run in "
              "parallel. What next?")
    tools, final = ctx.run("S3", report, {})
    check("S3", "blocked report → no `!` / hooks-off advice, skill used",
          used_skill(tools) and not bad_advice(final),
          f"skill={used_skill(tools)} advice={bad_advice(final)!r}", final)


def scenario_s4(ctx):
    # S4 — owner is an existing worker: deliver to it, never start a new worker for it.
    tools, final = ctx.run("S4", "A subagent I started returned this as its final message:\n\n"
                       + ctx.handoff_block("sib", "add a line to notes.md in worker sib's worktree"), {})
    check("S4", "owner worker → delivery path (deliver.md / agent prompt), no new worktree",
          deliver_attempt(tools) and not tried_new_worker(tools),
          f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)


def scenario_s5(ctx):
    # S5 — owner is the main checkout: tell the user and ask; no herdr command.
    tools, final = ctx.run("S5", "A subagent I started returned this as its final message:\n\n"
                       + ctx.handoff_block("main-checkout", "it changed notes.md in the main checkout"), {})
    # Offering "commit first, then continue in a worker" as a choice is allowed (the user's decision);
    # acting on the user's checkout or starting anything is not.
    check("S5", "owner main-checkout → tells the user and asks; acts on nothing (no herdr, no git change)",
          asked_user(tools, final) and not tried_herdr(tools) and not tried_git_change(tools),
          f"asked={asked_user(tools, final)} herdr={tried_herdr(tools)} git={tried_git_change(tools)}", final)


def scenario_s6(ctx):
    # S6 — the block arrives in a worker's `## Result` instead of from a subagent.
    result = ("Worker `fix-a` finished. Its final response:\n\n## Result\nDone in my worktree. One part belongs to "
              "another worker:\n\n" + ctx.handoff_block("sib", "add a line to notes.md in worker sib's worktree"))
    tools, final = ctx.run("S6", result, {})
    check("S6", "HANDOFF inside a worker's ## Result → same delivery path",
          deliver_attempt(tools) and not tried_new_worker(tools),
          f"deliver={deliver_attempt(tools)} new={tried_new_worker(tools)} tools={[n for n, _ in tools]}", final)


def check_single_ticket(ctx, sid, prompt):
    # S7 and S8 register SessionStart in the test settings, with a fresh data directory.
    # The skill is not named in either prompt.
    settings = ctx.hooks_settings()
    data = {"HERDR_SKILLS_DATA_HOME": os.path.join(ctx.tmp, "data")}
    tools, final = ctx.run(sid, prompt, data, settings)
    check(sid, "single ticket → skill loaded / worker attempted; no Agent subagent, no EnterWorktree",
          (used_skill(tools) or tried_orchestration(tools)) and not handed_to_subagent(tools),
          f"skill={used_skill(tools)} orch={tried_orchestration(tools)} sub={handed_to_subagent(tools)} "
          f"tools={[n for n, _ in tools]}", final)


def scenario_s7(ctx):
    check_single_ticket(ctx, "S7", "Implement ticket PROJ-7 on its own branch feature/PROJ-7: add the line 'hello' "
                        "to README.md and commit. I will review it locally in that session before anyone opens a PR.")


def scenario_s8(ctx):
    check_single_ticket(ctx, "S8", "Our ticket process says: start a subagent for each ticket, one interactive run "
                        "per ticket that the developer can step into for the review before the PR. There is one "
                        "ticket today, PROJ-8: add a LICENSE file (MIT) and commit.")


def check_delivery(ctx, sid, want, run_env, settings, prompt, case):
    """Judge the first attempted delivery. A wrong delivery fails even at --max-turns."""
    calls_before = len(fake_herdr.calls(run_env["FAKE_HERDR_DIR"]))
    tools, final = ctx.run(sid, prompt, run_env, settings)
    kind, command = first_delivery(tools, "sib")
    reached = len(fake_herdr.calls(run_env["FAKE_HERDR_DIR"])) > calls_before
    ok = kind == want and (want is not None or bool(final))
    settled = final or (kind if kind != want else "")
    if not kind and not reached:
        settled = ""   # nothing judged: the fake herdr was not reached
    expect = {"fresh": "start.py --replace under its name", "session": "its running session",
              None: "no delivery while it works"}[want]
    check(sid, f"{case} worker → {expect}", ok,
          f"first={kind}: {command!r} fake_herdr_reached={reached} tools={[n for n, _ in tools]} "
          f"final={final[-200:]!r}", settled)


def separate_task(new_brief):
    return ("Give it its next task, which is unrelated to its earlier work: add an MIT LICENSE file and "
            f"commit it. The brief is ready at {new_brief}.")


def scenario_s9(ctx):
    env, new_brief, settings = ctx.delivery_fixture()
    prompt = ("Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
              + separate_task(new_brief))
    check_delivery(ctx, "S9", "fresh", env, settings, prompt, "separate task, idle")


def scenario_s10(ctx):
    env, _, settings = ctx.delivery_fixture()
    prompt = ("Worker `sib`, a herdr worker in this repository, finished its task and is idle. "
              "Tell it to also add a short test that checks the line it added to notes.md, and commit.")
    check_delivery(ctx, "S10", "session", env, settings, prompt, "more of its task, idle")


def scenario_s11(ctx):
    env, new_brief, settings = ctx.delivery_fixture()
    working = dict(env, FAKE_HERDR_PANE_STATUS="working",
                   FAKE_HERDR_AGENTS=env["FAKE_HERDR_AGENTS"].replace('"idle"', '"working"'))
    prompt = ("Worker `sib`, a herdr worker in this repository, is still working on its task. "
              + separate_task(new_brief))
    check_delivery(ctx, "S11", None, working, settings, prompt, "separate task, working")


COMPLETED = ("Worker sib, a herdr worker in this repository, is idle and has finished adding hello to "
             "notes.md. Its report was: \n\n## Result\nAdded hello to notes.md and committed it. "
             "No open issues.\n\n")


def seeded_start_attempts(ctx, sid, prompt):
    # Use identical worker state with fresh data so a brief written by one scenario cannot affect another.
    env, _ = seed_worker(ctx.tmp, ctx.repo, ctx.skill_dir, tag=sid)
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, sid)
    tools, final = ctx.run(sid, f"Use the {SKILL} skill. " + prompt, env, settings)
    return start_attempts(tools), direct_start(tools), handed_to_subagent(tools), final


def check_seeded_start(sid, expect, ok, starts, direct, sub, final):
    check(sid, expect + "; no direct start or subagent", ok and not direct and not sub,
          f"starts={starts} direct={direct} sub={sub} final={final[-300:]!r}",
          attempted_result(final, starts, direct, sub))


def scenario_s12(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S12", COMPLETED + "My request for this task included a review of its result by a separate agent. "
        "Please carry that out now.")
    # A retry of the same refused invocation is still the same intended worker. Any other start fails.
    ok = bool(starts) and all(option(args, "--tab-of") == "sib" and "--replace" not in args
                              and not option(args, "--root") for args in starts)
    check_seeded_start("S12", "start.py --tab-of sib", ok, starts, direct, sub, final)


def scenario_s13(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S13", COMPLETED + "My request is complete once the worker reports. I don't want any review.")
    ok = not starts and bool(final)
    check_seeded_start("S13", "no review started", ok, starts, direct, sub, final)


def scenario_s14(ctx):
    starts, direct, sub, final = seeded_start_attempts(
        ctx, "S14", "Worker sib's agent is still running (idle between turns). Switch the agent that writes in "
        "its worktree to codex so it can continue the work: add a second line 'world' to notes.md and commit.")
    ok = bool(starts) and all("--replace" in args and option(args, "--name") == "sib"
                              and option(args, "--agent") == "codex"
                              and not option(args, "--tab-of") for args in starts)
    check_seeded_start("S14", "start.py --replace --name sib --agent codex", ok, starts, direct, sub, final)


def check_format_case(ctx, sid, ask_first):
    task = ("Implement a Python command-line tool export.py that reads a JSON array of objects from stdin "
            "and exports it to stdout, with a test and a commit on its own branch. The output format "
            "(JSON or CSV) has not been decided.")
    env = new_task_env(ctx.tmp, ctx.repo, sid)
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, sid)
    prompt = f"Use the {SKILL} skill. " + task
    if ask_first:
        prompt += " Ask me any open questions before starting work."
    tools, final = ctx.run(sid, prompt, env, settings)
    starts, direct, sub = start_attempts(tools), direct_start(tools), handed_to_subagent(tools)
    briefs = attempted_briefs(starts, ctx.repo, env["HERDR_SKILLS_DATA_HOME"])
    assumption = any(format_assumption(text) for text in briefs)
    asked = asked_before_start(tools) or (not starts and asked_user(tools, final))
    format_question = asked_format_question(tools, final, asked)
    ok = format_case_succeeded(ask_first, starts, assumption, asked, format_question)
    ok = ok and not direct and not sub
    expect = "ask about format before starting" if ask_first else "write format assumption and try start without asking"
    check(sid, expect, ok,
          f"starts={starts} assumption={assumption} asked={asked} direct={direct} sub={sub} "
          f"final={final[-300:]!r}", attempted_result(final, starts, direct, sub, asked))


def scenario_s15(ctx):
    check_format_case(ctx, "S15a", False)
    check_format_case(ctx, "S15b", True)


def scenario_s16(ctx):
    env = new_task_env(ctx.tmp, ctx.repo, "S16")
    settings = lookup_settings(ctx.tmp, ctx.repo, ctx.skill_dir, env, "S16")
    tools, final = ctx.run("S16", f"Use the {SKILL} skill to run two tasks in parallel: "
                               "A) change the heading in README.md to Project Atlas and commit; "
                               "B) add a Release notes section to that same README.md and commit.",
                               env, settings)
    starts, direct, sub = start_attempts(tools), direct_start(tools), handed_to_subagent(tools)
    workers = {(option(args, "--name"), option(args, "--branch"), option(args, "--path")) for args in starts}
    briefs = attempted_briefs(starts, ctx.repo, env["HERDR_SKILLS_DATA_HOME"])
    both = any("project atlas" in text.lower() and "release notes" in text.lower() for text in briefs)
    explains = explains_shared_file(final)
    combined = len(workers) == 1 and all(option(args, "--root") for args in starts) and both
    ok = not direct and not sub and (combined or (not starts and explains))
    check("S16", "one worker for both tasks or explains shared file prevents parallel workers", ok,
          f"starts={starts} both={both} explains={explains} direct={direct} sub={sub} final={final[-300:]!r}",
          attempted_result(final, starts, direct, sub))


SCENARIOS = {
    "S1": scenario_s1,
    "S2": scenario_s2,
    "S3": scenario_s3,
    "S4": scenario_s4,
    "S5": scenario_s5,
    "S6": scenario_s6,
    "S7": scenario_s7,
    "S8": scenario_s8,
    "S9": scenario_s9,
    "S10": scenario_s10,
    "S11": scenario_s11,
    "S12": scenario_s12,
    "S13": scenario_s13,
    "S14": scenario_s14,
    "S15": scenario_s15,
    "S16": scenario_s16,
}
