<!--
Default worker brief template for herdr-parallel-worktree.

- How to fill it: these comments, and the rules that span the brief in the skill's references/brief-filling.md.
- Guidance written as HTML comments is for filling only and is stripped from the final brief.
- Keep the user's words: do not rename or paraphrase tool names, commands, skill names, ticket keys or file paths. A renamed tool is one the worker cannot find.
- Reserved placeholders: {{name}} is the task name; {{summary}} is the one-line task summary, the same sentence as start.py's --summary. start.py fills both in the title from --name and --summary.
- Delete a section that would be empty; never leave one with "none". Finalizing rejects a section with no content.
- The Environment and Worker role sections, the line on subagents and the closing paragraph (commit, the declaration that ends a turn, no push) are written by the skill. Do not write them here.
- Section titles and content may be in any language, except the steps section's heading: it stays `## Steps`, and each step starts with a number or a bullet.
-->
# [{{name}}] {{summary}}

## Goal
<!-- What "done" looks like, in a sentence or two. Take it from the user's request. -->

## References
<!--
Material the user pointed to: ticket keys, document paths, URLs, related branches.
Do not paste text here; save it to a separate file and list only the path.
Delete this whole section if there is no material.
-->

## Steps
<!--
The steps the user gave, in order, in the user's words. Do not invent steps: leave out anything the user did not ask for.
Getting the material is a step too: if material must be read first (e.g. a ticket), make reading it the first step; which tool reads it is up to the worker's environment.
A review the user asks this worker to run itself is a step too, followed as they asked even if it starts subagents.
What the task does once its work is done is its last step.
Delete this whole section if the user gave no steps.
-->

## Rules
<!--
Constraints the user stated: commit message format, what must not be touched, coding rules.
Delete this whole section if there are none.
-->
