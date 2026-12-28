# Claude Config

Personal [Claude Code](https://docs.anthropic.com/en/docs/claude-code) configuration files.

## Usage

These files live in `~/.claude/` and are automatically picked up by Claude Code. To use them, clone this repo into your home directory:

```bash
git clone git@github.com:EduardoPamplona/claude-config.git ~/.claude
```

Or cherry-pick individual files into your own `~/.claude/` setup.

## Hooks

`settings.json` is not tracked, so register each hook by hand on every machine.

`skills/orchestrator/scripts/guard.py` holds a session in orchestrator mode to deciding and dispatching (see
`skills/orchestrator/SKILL.md`). It does nothing in any other session. Register `python -I
"C:/Users/U005017/.claude/skills/orchestrator/scripts/guard.py"` beside the existing hooks, under four events:

- `hooks.PreToolUse` with the matcher `Bash|Edit|Write|NotebookEdit|Agent|Task|Read|Grep`: allows an orchestrator's
  commands and dispatches to the role agents in `agents/`, and names the role for anything else.
- `hooks.SessionStart` with the matcher `compact|resume|clear`: prints the role card and the status again.
- `hooks.SubagentStop`: logs what each agent cost and the result it claims.
- `hooks.UserPromptSubmit`: tells a session whose prompt names the orchestrator or coordinator role to load the skill.

`python -I skills/orchestrator/scripts/test_orchestrator.py` runs the guard's tests against a temporary home.

<!-- orchestration probe 2, do not merge -->
