#!/usr/bin/env bash
payload=$(cat)
[ -z "$(jq -r '.agent_id // ""' <<<"$payload" 2>/dev/null)" ] || exit 0
prompt=$(jq -r '.prompt // ""' <<<"$payload" 2>/dev/null | head -c 2000)
case "$prompt" in *"<task-notification>"*|*"SYSTEM NOTIFICATION"*|*"<cross-session-message"*|*"<side-sessions-event>"*|*"<ci-monitor-event>"*) exit 0 ;; esac
if grep -qiE '\b(orchestrator|coordinator)\b' <<<"$prompt"; then
  echo "This prompt names the orchestrator role. If Eduardo is asking this session to orchestrate or coordinate work (not talking about orchestrators), load the \`orchestrate\` skill and run its Start or Adopt before any other work."
fi
exit 0
