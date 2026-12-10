#!/usr/bin/env bash
#
# Claude Code Stop hook: when the agent ends a turn with changed files, run the stages of STOP_STAGES
# (check.config, project.config; default: fast, test, build). A failure blocks the stop (exit 2) and the output goes
# back to the agent to fix. The build stage does nothing while BUILD_CMD is "none" or empty.
# Docs-only changes (*.md) are skipped. After 3 failed runs in a row the agent may stop, so a check
# it cannot fix doesn't keep it looping; the failure is then reported to the human.
# The stages run under STOP_TIMEOUT seconds in total (default 540, below the 600 s of the hook in
# .claude/settings.json). A slower suite is not a failing check: the hook says so and lets the agent
# stop; a person decides to set STOP_STAGES=fast in project.config and CI runs the test stage.

cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
state_dir="$(git rev-parse --git-dir)/agent-checks"
mkdir -p "$state_dir"

fingerprint="$( { git diff HEAD -- . ':!*.md'
    git ls-files -oz --exclude-standard -- . ':!*.md' | xargs -0 -r sha1sum
} | sha1sum | cut -d' ' -f1)"

[[ -f "$state_dir/passed" && "$(cat "$state_dir/passed")" == "$fingerprint" ]] && exit 0

mapfile -t cfg < <(bash -c 'source ./check.config 2>/dev/null; [[ -f project.config ]] && source ./project.config 2>/dev/null; printf "%s\n%s\n" "${STOP_STAGES:-fast test}" "${STOP_TIMEOUT:-540}"')
stages="${cfg[0]:-fast test}"; stop_timeout="${cfg[1]:-540}"
[[ "$stop_timeout" =~ ^[0-9]+$ ]] || stop_timeout=540
# `timeout` ends the stage and its children; without it (macOS without coreutils) the stages run unlimited.
have_timeout=false; command -v timeout >/dev/null 2>&1 && have_timeout=true
deadline=$(( SECONDS + stop_timeout ))
output=""; ok=true; timed_out=false
for stage in $stages; do
    [[ "$stage" =~ ^[a-z][a-z-]*$ ]] || continue
    if $have_timeout; then
        left=$(( deadline - SECONDS )); [[ $left -lt 1 ]] && left=1
        out="$(timeout -k 10 "$left" scripts/check "$stage" 2>&1; echo "exit:$?")"
        rc="${out##*exit:}"; out="${out%exit:*}"
        if [[ "$rc" == 124 || "$rc" == 137 ]]; then timed_out=true; ok=false; break; fi
        # shellcheck disable=SC2001
        out="$(sed 's/\x1b\[[0-9;]*m//g' <<<"$out")"
    else
        out="$(scripts/check "$stage" 2>&1 | sed 's/\x1b\[[0-9;]*m//g')"
    fi
    output+="$out"$'\n'
    if [[ "$out" != *"ALL CHECKS PASSED"* || "$out" == *FAILED* ]]; then ok=false; break; fi
done
if $timed_out; then
    echo "{\"systemMessage\": \"The stages ($stages) took longer than the Stop hook allows ($stop_timeout s). This is not a failing check: a person sets STOP_STAGES=fast in project.config, and CI runs the test stage. Say so in the handover.\"}"
    exit 0
fi
if $ok; then
    printf '%s' "$fingerprint" >"$state_dir/passed"
    rm -f "$state_dir/failures"
    exit 0
fi

count=$(( $(cat "$state_dir/failures" 2>/dev/null || echo 0) + 1 ))
if [[ $count -ge 3 ]]; then
    rm -f "$state_dir/failures"
    echo '{"systemMessage": "scripts/check failed 3 times in a row; the agent stopped without passing checks. Say so in the handover."}'
    exit 0
fi
echo "$count" >"$state_dir/failures"

{
    echo "scripts/check failed (Stop hook). Fix the cause; never weaken a test, check or guardrail."
    echo
    printf '%s\n' "$output" | tail -n 80
} >&2
exit 2
