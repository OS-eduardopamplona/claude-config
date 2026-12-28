# Adopt

On Eduardo's typed "orchestrate `<KEY>`" when `<KEY>` already has a STATE.md from an earlier design (slot tasks, or
a pool whose orchestrator is gone), or an orchestrator-mode folder `~/.claude/orchestrators/<key>/`. Adopt needs the
typed turn because it starts a pool.

1. Run Start step 1. Read the old state: STATE.md, or for orchestrator mode the `adopt-tickets.md` its orchestrator
   wrote at cutover (one line per ticket: key, status, PR, branch, worktree, notes).
2. **Stop the old design.** When `get_session` finds the old orchestrator, message it
   (`mcp__ccd_session_mgmt__send_message`): `You are replaced as the <KEY> orchestrator by <your id>. Delete your tick
   cron, change nothing else, end your turn.` Delete every old scheduled task of `<KEY>` (`<key>-slot-*`,
   `<key>-keeper*`, `<key>-pickup*`) with `delete_scheduled_task`; deleting a task also archives its run, which stops
   an old worker still at work.
3. Rewrite STATE.md in the layout of [state.md](state.md): keep Decisions, Rules and every ticket row; set
   `Orchestrator` to your id and `Family notes` to your notes folder; empty the Log to one line naming the adoption;
   record the old worker of each row in its Notes (`was <local_ id>, notes <path>`).
4. Run Start steps 3, 5 and 6. Size the pool to Eduardo's number, or to the open PRs plus the slot count when that is
   more, and fill it (Start step 7).
5. **Hand each open PR to a worker:** for every `in-review` row and every `working` row with a pushed branch, message
   a free worker the Adopt PR brief ([briefs.md](briefs.md)), and set the Pool and Tickets rows. These claims ignore
   the slot gate: the PRs exist already.
6. Archive each old worker session that is still listed and the old orchestrator once its rows are handed over and it
   has ended its turn (`archive_session`). A refusal (live background work) goes in that row's Notes, and every tick
   retries it.
7. Run a Tick.

Done when no scheduled task or tick cron of the old design remains for `<KEY>`, every open PR has a pool worker, and
the old sessions are archived or listed with their refusal.
