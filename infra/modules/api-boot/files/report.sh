#!/usr/bin/env bash
# Runs one boot step and says on the serial console how it went, so "Get system log" shows why a
# step failed on a machine that has no way in. Usage: report.sh <step> <command> [arguments...].
# It writes to the kernel log, which always reaches the console, and keeps the step's own exit
# status so systemd sees what it saw. On a failure it adds the last few lines the step printed,
# each cut short and with anything that looks like a password, a token, a key or a connection
# address hidden. The sink can be changed for a test.
set -uo pipefail

step="$1"
shift
sink=${LEDGER_REPORT_SINK:-/dev/kmsg}
out=$(mktemp)
trap 'rm -f "$out"' EXIT

say() { printf '<3>ledger-api: %s\n' "$*" >> "$sink" 2>/dev/null || true; }

"$@" > "$out" 2>&1
status=$?
cat "$out"

if [ "$status" -eq 0 ]; then
  say "step $step ok"
  exit 0
fi

say "step $step failed with status $status"
tail -n 6 "$out" \
  | sed -E 's#[A-Za-z][A-Za-z0-9+.-]*://[^[:space:]]*#[address hidden]#g; s#(authorization)[=: ]+.*#\1: [hidden]#Ig; s#(password|passwd|pwd|token|secret|key)([=: ]+)[^[:space:]]+#\1\2[hidden]#Ig' \
  | cut -c1-300 \
  | while IFS= read -r line; do say "$step: $line"; done
exit "$status"
