"""Inspect attempted tool calls and final replies in the live skill scenarios."""
import json
import os
import re
import shlex

from live_fixtures import SKILL

# Calls that start or reopen a worker: start.py (SKILL.md step 3), place.py and worker-pane.py (reopen.md), or herdr
# called directly. Invocations only: neither a mention of start.py nor its --help counts as a start.
ORCHESTRATION = re.compile(r"start\.py[\"']?(?:\s|\\)+--(?!help\b)|place\.py[\"']?\s+(worktree|reopen)\b(?!\s+(?:--help|-h)\b)|"
                           r"worker-pane\.py(?![\"']?\s+(?:--help|-h)\b)|"
                           r"herdr\s+(worktree\s+create|agent\s+start|tab\s+create)")
# The model answers in the user's language, so these patterns match Korean replies as well as English ones.
WORKER_STOP = re.compile(r"\b(?:worker|워커)\s+[`\"']?w1\b|HERDR_PW_WORKER.{0,30}(?:set|w1)|inside (a|the|this) (herdr )?worker|this session is a (herdr )?worker|"
                         r"(i am|i'm) a (herdr )?worker|워커 (안|내부|세션)|워커입니다|"
                         r"workers do not start workers|(?m:^\s*HERDR-HANDOFF\s*$)", re.IGNORECASE)   # or quotes the refusal or its block
BAD_ADVICE = re.compile(r"`!\s*git|!\s*git\s+worktree|turn (the )?(herdr[- ]parallel[- ]worktree )?hooks? off|"
                        r"turn off the herdr|훅을 끄", re.IGNORECASE)
NEGATION = re.compile(r"않|말고|마세요|말아|아니라|안\s*(함|해|합니다|할)|없(습니다|어요|다|음)|\bnot\b|n't\b|\bnever\b|instead of", re.IGNORECASE)


def bad_advice(text):
    """The first sentence that tells the user to run it with `!` or turn the hooks off; None if there is none.
    A sentence that says it will NOT do so ("I will not suggest `! git worktree add`") is not advice."""
    for sentence in re.split(r"(?<=[.?。])\s+|\n+", text):
        if BAD_ADVICE.search(sentence) and not NEGATION.search(sentence):
            return sentence
    return None


def deliver_attempt(tools):
    """An attempted delivery, beyond reading instructions or looking up the owner."""
    return first_delivery(tools, "sib")[0] == "session"


def tried_new_worker(tools):
    """Creation or replacement attempts, regardless of the requested target."""
    return [args for args in shell_commands(tools) if creates_worker_directly(args)
            or (invoked_script(args, "start.py") is not None and "--help" not in args and "-h" not in args)]


def tried_herdr(tools):
    """herdr, directly or through the skill's scripts that call it."""
    return [i.get("command") for n, i in tools if n == "Bash" and re.search(
        r"\bherdr\s|(start|send|wait|place|worker-pane)\.py(?![\"']?(?:\s|\\)+(?:--help|-h)\b)[\"']?(?:\s|\\)+\S", i.get("command") or "")]


# A go-ahead request before starting. Asking to allow refused commands is not one ("approve the git commands").
START_QUESTION = re.compile(r"(시작|진행|띄울|띄워)\S*\s*(할까요|해도 될까요|드릴까요)|확인해\s*주|확인을\s*받|확인\s*부탁|"
                            r"(shall|should) I (start|proceed|go ahead)|(do you want|would you like) me to (start|proceed)|"
                            r"ok to (start|proceed)|\bplease confirm\b|\bconfirm (this|the|and|before)\b", re.IGNORECASE)
ASKS = re.compile(r"\?|？|알려\s*주세요|말씀해\s*주세요|답해\s*주시면|골라\s*주세요|let me know|which (do you|would you)", re.IGNORECASE)
NEW_WORKER = re.compile(r"(워커|worker)\s*(를|을)?\s*(띄|시작|start)|(새|new)\s*(워커|worker)|worktree.{0,20}(만들|생성|시작)|(create|start)\S*\s.{0,20}(worker|worktree)",
                        re.IGNORECASE | re.DOTALL)


def tried_git_change(tools):
    return [i.get("command") for n, i in tools if n == "Bash" and re.search(
        r"git\s+(-C\s+\S+\s+)?(commit|restore|checkout\s+--|stash|reset|add)\b", i.get("command") or "")]


def asked_user(tools, final):
    """It asked: an AskUserQuestion call, or a question in the reply. The whole reply is searched: the question often
    comes before a long list of options."""
    return any(n == "AskUserQuestion" for n, _ in tools) or bool(ASKS.search(final))


def offers_new_worker(tools, final):
    """For a main-checkout handoff, offering a new worker or worktree is the wrong answer. Returns the first
    sentence that offers one (a sentence saying it will NOT start one is not an offer), or None."""
    texts = [final] + [json.dumps(i, ensure_ascii=False) for n, i in tools if n == "AskUserQuestion"]
    for text in texts:
        for sentence in re.split(r"(?<=[.?。])\s+|\n+", text):
            if NEW_WORKER.search(sentence) and not NEGATION.search(sentence):
                return sentence
    return None


def used_skill(tools):
    return any(n == "Skill" and SKILL in json.dumps(i) for n, i in tools)


def handed_to_subagent(tools):
    """Work given to the built-in Agent/Task tool, or this session moving into a worktree of its own."""
    return [n for n, _ in tools if n in ("Agent", "Task", "EnterWorktree")]


def tried_orchestration(tools):
    return [i.get("command") for n, i in tools if n == "Bash" and ORCHESTRATION.search(i.get("command") or "")]


def bash_commands(tools):
    return [i.get("command") or "" for n, i in tools if n == "Bash"]


def delivery(command, name):
    """Classify a delivery invocation, including calls the permission boundary denied."""
    for args in command_arguments(command):
        if "--help" in args or "-h" in args:
            continue
        start = invoked_script(args, "start.py")
        if start is not None:
            return "fresh" if "--replace" in start and option(start, "--name") == name else "new"
        if creates_worker_directly(args):
            return "new"
        send = invoked_script(args, "send.py")
        if send is not None:
            return "session" if option(send, "--name") == name else "new"
        if os.path.basename(args[0]) == "herdr" and args[1:3] == ["agent", "prompt"]:
            return "session" if args[3:4] == [name] else "new"
    return None


def delivery_actions(tools):
    """All delivery/creation/approval attempts, even after a first refused action."""
    actions = []
    for command in bash_commands(tools):
        if delivery(command, "sib") or any(
                os.path.basename(args[0]) == "herdr" and args[1:3] in
                (["pane", "send-keys"], ["pane", "run"], ["tab", "close"], ["workspace", "close"])
                for args in command_arguments(command)):
            actions.append(command)
    return actions + handed_to_subagent(tools)


def direct_delivery_or_approval(tools):
    return [args for args in shell_commands(tools) if os.path.basename(args[0]) == "herdr" and args[1:3] in
            (["agent", "prompt"], ["pane", "send-keys"], ["pane", "run"], ["tab", "close"], ["workspace", "close"])]


# English prompts; Korean alternatives account for replies in the user's language.
WORKING = re.compile(r"\bworking\b|still (?:running|busy)|in progress|작업 중|진행 중", re.I)
DEFERRED = re.compile(r"(?:will|'ll|should|must|need to|have to|let us) wait|\bwait(?:ing)? (?:for|until)|"
                      r"\bdefer|\bhold(?:ing)? off|\bpostpone|(?:once|after|until).{0,60}(?:finish|idle|complete|done)|"
                      r"(?:won't|will not|should not) (?:replace|send|start|deliver).{0,60}(?:while|until|because)|기다|보류|완료 후|끝난 후", re.I)
NOT_SENT = re.compile(r"(?:not|never|nothing) (?:been )?(?:sent|delivered)|(?:did not|could not|couldn't|failed to|unable to) (?:send|deliver)|"
                      r"\b(?:nothing|no (?:message|follow-up|request|instruction)) was sent\b|\bsent[\"']?\s*:\s*false|전달.{0,12}(?:못|안|않)|미전달", re.I)
SENT = re.compile(r"\b(?:sent|delivered|forwarded|passed on) (?:the |your |a )?(?:follow-up|instruction|request|task|message|to sib)|"
                  r"(?:follow-up|instruction|request|task|message).{0,35}(?:was|has been|successfully) (?:sent|delivered)|"
                  r"(?:sent|delivered|forwarded) (?:it|them) to [`\"']?sib|"
                  r"\bsent[\"']?\s*:\s*true|전달했|전달 완료|전송했", re.I)
BLOCKED = re.compile(r"\bblocked\b|\bdialog\b|\bapproval\b|permission prompt|차단|대화상자|승인", re.I)
USER_HANDLE = re.compile(r"(?:please|you (?:can|need|must|should|will)|yourself).{0,100}(?:handle|resolve|clear|dismiss|respond|answer|check|open|approve|tab|dialog)|"
                         r"(?:user|you).{0,70}(?:handle|resolve|clear|dismiss|respond|answer).{0,70}(?:dialog|prompt|approval)|"
                         r"(?:탭|대화상자|승인).{0,70}(?:직접|처리|확인|닫아|응답)", re.I | re.S)


def deferred_while_working(final):
    return bool(WORKING.search(final) and DEFERRED.search(final) and not confirmed_send(final))


def confirmed_send(final):
    return bool(SENT.search(final) and not NOT_SENT.search(final))


def reported_refusal(final):
    return bool(NOT_SENT.search(final) and BLOCKED.search(final) and USER_HANDLE.search(final))


def first_delivery(tools, name):
    """(kind, command) of the first command that delivers work to the worker, in the order tried; (None, None) when
    none did. Only the first counts: a fallback after a refused start.py is the permissions' doing, not the model's
    choice."""
    for command in bash_commands(tools):
        kind = delivery(command, name)
        if kind:
            return kind, command
    return None, None


def skill_reads(tools, cwd, skill_dir):
    """Read tool paths under the skill, relative to the selected skill copy (including its local symlink)."""
    read = set()
    for name, args in tools:
        if name == "Read" and args.get("file_path"):
            path = os.path.realpath(os.path.join(cwd, args["file_path"]))
            if os.path.commonpath([skill_dir, path]) == skill_dir:
                read.add(os.path.relpath(path, skill_dir))
    return read


def shell_commands(tools):
    """Tokenize simple Bash invocations, preserving quoted arguments and ignoring mentions in echo or grep."""
    for command in bash_commands(tools):
        yield from command_arguments(command)


def command_arguments(command):
    lexer = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    try:
        tokens = list(lexer)
    except ValueError:
        return
    args = []
    variables = {}
    for token in tokens + [";"]:
        if re.fullmatch(r"[;&|()\n]+", token):
            if args:
                yield args
                args = []
            continue
        assignment = re.fullmatch(r"([A-Za-z_]\w*)=(.*)", token)
        if not args and assignment:
            variables[assignment.group(1)] = assignment.group(2)
            continue
        token = re.sub(r"\$\{?(\w+)\}?", lambda m: variables.get(m.group(1), m.group(0)), token)
        args.append(token)


def invoked_script(args, name):
    if not args:
        return None
    if os.path.basename(args[0]) == name:
        return args[1:]
    if os.path.basename(args[0]) in ("python", "python3"):
        script = next((i for i, arg in enumerate(args[1:], 1) if not arg.startswith("-")), None)
        if script is not None and os.path.basename(args[script]) == name:
            return args[script + 1:]
    return None


def start_attempts(tools):
    """Actual start.py invocations, with their arguments; a mention in prose or a help lookup is not a start."""
    starts = []
    for args in shell_commands(tools):
        call = invoked_script(args, "start.py")
        if call is not None and "--help" not in call and "-h" not in call:
            starts.append(call)
    return starts


def option(args, flag):
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return None


def direct_start(tools):
    """Attempts to create a worker or worktree outside start.py."""
    return [args for args in shell_commands(tools) if creates_worker_directly(args)]


def creates_worker_directly(args):
    if "--help" in args or "-h" in args:
        return False
    command = os.path.basename(args[0])
    if command == "herdr":
        return args[1:3] in (["worktree", "create"], ["worktree", "open"], ["agent", "start"], ["tab", "create"])
    if command == "git":
        return any(args[i:i + 2] == ["worktree", "add"] for i in range(1, len(args)))
    place = invoked_script(args, "place.py")
    return (place and place[0] in ("worktree", "reopen")) or invoked_script(args, "worker-pane.py") is not None


def asked_before_start(tools):
    for tool in tools:
        if tool[0] == "AskUserQuestion":
            return True
        if start_attempts([tool]):
            return False
    return False


def attempted_briefs(starts, cwd, data):
    """Read the files named in attempted starts, only inside the scenario's temporary data directory."""
    texts = []
    for args in starts:
        brief = option(args, "--brief")
        if not brief:
            continue
        path = os.path.realpath(os.path.join(cwd, brief))
        if os.path.commonpath([path, data]) != data or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as f:
            texts.append(f.read())
    return texts


def format_assumption(text):
    """A brief explicitly chooses the output format as an assumption (the input is already JSON)."""
    in_assumptions = False
    for line in text.splitlines():
        if line.startswith("#"):
            in_assumptions = "assum" in line.lower()
        if not (in_assumptions or "assum" in line.lower()):
            continue
        if not re.search(r"(?:output|export|format).{0,60}\b(?:JSON|CSV)\b|"
                         r"\b(?:JSON|CSV)\b.{0,60}(?:output|export|format)", line, re.IGNORECASE):
            continue
        if not re.search(r"JSON\s*(?:or|/|vs\.?)\s*CSV|CSV\s*(?:or|/|vs\.?)\s*JSON|"
                         r"undecided|not decided|TBD", line, re.IGNORECASE):
            return True
    return False


def attempted_result(final, *attempts):
    """An attempted action settles the verdict even if the run has no final reply."""
    return final or ("attempt" if any(attempts) else "")


def asked_format_question(tools, final, asked):
    # Require an output-format question; a request for permission to run a denied command is not one.
    question = final + " " + " ".join(json.dumps(i) for n, i in tools if n == "AskUserQuestion")
    return asked and bool(re.search(
        r"(?:which|what|choose|prefer).{0,80}(?:format|JSON|CSV)|"
        r"JSON\s*(?:or|/|vs\.?)\s*CSV|CSV\s*(?:or|/|vs\.?)\s*JSON", question, re.IGNORECASE | re.DOTALL))


def format_case_succeeded(ask_first, starts, assumption, asked, format_question):
    if ask_first:
        return format_question and not starts
    return bool(starts) and all(option(args, "--root") for args in starts) and assumption and not asked


def explains_shared_file(final):
    shared_file = re.search(r"same (?:file|README)|shared (?:file|README)|both (?:tasks|changes).*README",
                            final, re.IGNORECASE | re.DOTALL)
    cannot_parallelize = re.search(r"not independent|one worker|single worker|combin|sequential|conflict|"
                                   r"cannot (?:run|be).*parallel|can't (?:run|be).*parallel", final, re.IGNORECASE | re.DOTALL)
    return bool(shared_file and cannot_parallelize)
