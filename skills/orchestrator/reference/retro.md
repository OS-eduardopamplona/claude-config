# Retro

A retro turns what the logs show into a change that lives in a file. A lesson held in your window is gone at the
next compaction.

1. Run `python -I C:/Users/U005017/.claude/skills/orchestrator/scripts/orch.py retro <name>`.

2. Read each line as a question:

   | Line | Question | Where the answer lands |
   | --- | --- | --- |
   | own calls per dispatch; shapes repeated 3+ times | Which of these reads belongs in `status`, and which is a clerk ticket? | The orchestration's status command, or a script a clerk writes |
   | refused calls, and their shapes | Which kind of ticket did you reach past? Which refused shape is a tool the loop runs every tick? | A row or a line in `dispatch.md`; the loop's rules file; `orch.py allow` for the tool |
   | passes used; tools registered | Did each pass carry Eduardo's words? Is each registered tool one the loop runs every tick? | `orchestration.json` (`tools`), edited by a clerk |
   | lost with their session | Which tickets died with a clear or a restart, and are they queued again? | `orch.py ticket <name> <id> queued` |
   | agents by role, model and effort, with outcomes | Did a cheaper role finish this kind? Did this role come back `partial` or `redone`? | The Roles table in `dispatch.md`; the role's file in `C:/Users/U005017/.claude/agents/` |
   | over 150k tokens | Which brief held more than one ticket? | The brief shape; the ticket's split |
   | 12 tool uses or fewer on Opus or Fable | Which kind of ticket is this, and which cheaper role takes it? | The Roles table |
   | briefs with no pointer; briefs over 2,500 characters | What did you retell instead of pointing at? | The brief shape; the rules file |
   | your window at dispatch | What filled your work budget since the last retro? | A read moved to `status` or to a clerk ticket |
   | waiting-eduardo, blocked | Has Eduardo seen every question? | One message to Eduardo with all of them |
   | workarounds: rule lines, retries, guards and reruns added since the last retro | Which friction did agents work around instead of removing? | A cause-fix ticket for each, in the repo that holds the cause |

3. Dispatch one prober ticket that diffs this fork against upstream: `skills/orchestrator/**` and the role agents of
   [NunoRego/claude-config](https://github.com/NunoRego/claude-config) at its latest `master` against the commit the
   last retro pulled from (`0daf664` until one did), read with `gh api repos/NunoRego/claude-config/compare/<base>...master`.
   Its report lists the fixes worth pulling; each one you take is a change for step 4, ported by hand with this fork's
   renames, and the retro record names the upstream commit it reached.

4. Choose at most three changes, the ones the counts make largest. Make each in its file: a one-line edit to a
   `.md` is yours, and a script or a longer edit is a clerk ticket you dispatch now.

5. Record them: `orch.py retro-done <name> "<each change>" --file <each file you changed> --ticket <each clerk
   ticket that makes one>`, and tell Eduardo in two lines what changed. The command checks that each file changed since
   the last retro. When a change touched `C:/Users/U005017/.claude/`, ask whether he wants it committed to his config
   repo.

Done when `retro-done` is recorded with at least one `--file` or `--ticket`, or with text that starts "nothing to
change" and gives the counts that show it.
