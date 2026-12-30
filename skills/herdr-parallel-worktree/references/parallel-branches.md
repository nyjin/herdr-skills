# Parallel branches and merges

To merge a single branch, only "A merge" below applies.

Before reporting branches that ran in parallel as ready, check them for conflicts without a checkout, in the order they would be merged (the order the tasks were given, unless the user names another), each against the result of the ones before it. It needs git 2.38 or later; with an older git, report that the check could not run, and use no other method. `<target branch>` is the branch the workers started from, unless the user names another:

```bash
git -C "$ROOT" merge-tree --write-tree <target branch> <first branch>    # prints the merged tree; exit 1: a conflict
git -C "$ROOT" commit-tree <that tree> -p <target branch> -p <first branch> -m check    # the result so far
git -C "$ROOT" merge-tree --write-tree <that commit> <next branch>
```

Neither command moves a branch or touches a checkout.

- **A conflict**: report it to the user with the branches and files involved. A fix they ask for goes to the worker whose branch comes later in the merge order, which brings its branch up to date with the earlier one as the repository's conventions say (merge or rebase), asking when they say neither.
- **A merge**, of one branch or several, only when the user asks: merge each with the command below, in that order, into `<target branch>` in `CHECKOUT` (ask first when it has uncommitted changes or is not on that branch: a detached `HEAD`, or the user named another branch), and run the repository's checks on the result, before any push. Report a failing check with the branches involved and push nothing. You do this yourself: no worker is started to integrate them.

```bash
git -C "$CHECKOUT" merge --no-ff <branch> -m '<subject>' -m '<body>' -m '<trailers>'
```

The subject follows the repository's own merge subjects; the trailers are the ones this session's instructions ask for. Write no message file: `git merge` reads none from standard input.
