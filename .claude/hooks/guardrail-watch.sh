#!/usr/bin/env bash
#
# Claude Code hook that catches writes to guardrail files which no command text shows: a script
# the agent wrote and ran, make, npm run, a generated file, a git command. protect-paths.sh reads
# command text only; this hook compares the files after the fact, so every route is caught.
#
#   guardrail-watch.sh record    SessionStart, UserPromptSubmit: record the state of every file that
#                                matches .guardrails (content hash and executable bit), tracked or
#                                not, and keep a copy of each file. A person's edit between two
#                                prompts becomes the new state.
#   guardrail-watch.sh check     PostToolUse on Bash: a changed, added or removed guardrail file
#                                exits 2 with the file names and the way out.
#   guardrail-watch.sh stop      Stop: the same. The second block in a row ends in a message, so a
#                                turn can end; the handover then names the files.
#   guardrail-watch.sh restore   put the guardrail files back into the recorded state: a changed or
#                                removed file from its copy, an added file deleted.
#
# The state lives in .git/dev-standard/ (a guardrail path for protect-paths.sh and in the sandbox
# denyWrite list). A script that rewrites that folder too is not caught here; the CI job
# `guardrails` stays the binding gate. Needs bash, git, grep and sed.

mode="${1:-check}"
root="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
list="$root/.guardrails"
input=""; [[ "$mode" == stop ]] && input="$(cat)"
[[ -f "$list" ]] || exit 0
gitdir="$(git -C "$root" rev-parse --absolute-git-dir 2>/dev/null)" || exit 0
dir="$gitdir/dev-standard"
state="$dir/guardrails.state"
copies="$dir/guardrails"

# The state: one line per guardrail file, "<hash> <x|-> <path>", tab separated.
snapshot() {
    local pats files=() hashes=() f i
    pats="$(mktemp)" || return 1
    grep -vE '^[[:space:]]*(#|$)' "$list" | tr -d '\r' > "$pats"
    [[ -s "$pats" ]] || { rm -f "$pats"; return 0; }
    # tracked files (also when deleted from the folder) and untracked files that git does not ignore
    while IFS= read -r -d '' f; do files+=("$f"); done < <(git -C "$root" ls-files -z --cached --others --exclude-standard 2>/dev/null \
        | tr '\0' '\n' | grep -E -f "$pats" | tr '\n' '\0' | sort -zu)
    rm -f "$pats"
    local present=()
    for f in "${files[@]}"; do [[ -e "$root/$f" ]] && present+=("$f"); done
    if (( ${#present[@]} )); then
        mapfile -t hashes < <(cd "$root" && printf '%s\n' "${present[@]}" | git hash-object --stdin-paths 2>/dev/null)
    fi
    i=0
    for f in "${files[@]}"; do
        if [[ -e "$root/$f" ]]; then
            printf '%s\t%s\t%s\n' "${hashes[i]:-unreadable}" "$([[ -x "$root/$f" ]] && echo x || echo -)" "$f"; i=$((i + 1))
        else printf 'missing\t-\t%s\n' "$f"; fi
    done
}

record() {
    local new old f h x
    mkdir -p "$dir" "$copies" || return 1
    new="$(snapshot)" || return 1
    declare -A before=()
    if [[ -f "$state" ]]; then
        while IFS=$'\t' read -r h x f; do before["$f"]="$h"; done < "$state"
    fi
    # keep a copy of every file that is new or changed since the last record
    while IFS=$'\t' read -r h x f; do
        [[ -n "$f" && "$h" != missing ]] || continue
        if [[ "${before[$f]:-}" != "$h" || ! -e "$copies/$f" ]]; then
            mkdir -p "$copies/$(dirname "$f")" && cp -p "$root/$f" "$copies/$f" 2>/dev/null
        fi
    done <<<"$new"
    printf '%s\n' "$new" > "$state.tmp" && mv "$state.tmp" "$state"
}

# Prints the differences against the recorded state, one per line: "modified|added|removed <path>".
differences() {
    local new h x f
    declare -A old=() cur=()
    while IFS=$'\t' read -r h x f; do old["$f"]="$h $x"; done < "$state"
    new="$(snapshot)" || return 1
    while IFS=$'\t' read -r h x f; do
        [[ -n "$f" ]] || continue
        cur["$f"]="$h $x"
        if [[ -z "${old[$f]:-}" ]]; then
            [[ "$h" == missing ]] || echo "added $f"
        elif [[ "${old[$f]}" != "$h $x" ]]; then
            if [[ "$h" == missing ]]; then echo "removed $f"; else echo "modified $f"; fi
        fi
    done <<<"$new"
    for f in "${!old[@]}"; do
        [[ -n "${cur[$f]:-}" || "${old[$f]%% *}" == missing ]] || echo "removed $f"
    done
}

restore() {
    local kind f
    [[ -f "$state" ]] || { echo "guardrail-watch: no recorded state; nothing to restore." >&2; return 1; }
    while IFS=' ' read -r kind f; do
        [[ -n "$f" ]] || continue
        case "$kind" in
            added) rm -f "$root/$f" ;;
            *) if [[ -e "$copies/$f" ]]; then mkdir -p "$root/$(dirname "$f")" && cp -p "$copies/$f" "$root/$f"
               else echo "guardrail-watch: no recorded copy of $f; restore it with git." >&2; fi ;;
        esac
    done < <(differences | sort -u)
}

case "$mode" in
    record) record; exit 0 ;;
    restore) restore; exit $? ;;
    check|stop) ;;
    *) echo "usage: guardrail-watch.sh record|check|stop|restore" >&2; exit 1 ;;
esac

if [[ ! -f "$state" ]]; then record; exit 0; fi   # the first call is the baseline
diffs="$(differences | sort -u)"
if [[ -z "$diffs" ]]; then rm -f "$dir/stop-blocked"; exit 0; fi

report() {
    echo "Blocked: guardrail files (.guardrails) differ from the state recorded at the start of this turn:"
    sed -E 's/^(modified|added|removed) /  \1: /' <<<"$diffs"
    echo "Writing a guardrail file by any route (a script, an interpreter, a generated file, a git command) counts as editing it, and only a person does that."
    echo "Put the files back: bash .claude/hooks/guardrail-watch.sh restore (changed and removed files return from the recorded copy, added files are deleted)."
    echo "Or leave the change to a person and name the files in the handover or PR."
}
if [[ "$mode" == stop ]]; then
    if [[ -f "$dir/stop-blocked" || "$input" =~ \"stop_hook_active\"[[:space:]]*:[[:space:]]*true ]]; then
        rm -f "$dir/stop-blocked"
        names="$(sed -E 's/^[a-z]+ //' <<<"$diffs" | tr '\n' ' ')"
        echo "{\"systemMessage\": \"Guardrail files still differ from the recorded state: ${names}. The agent stopped without restoring them. Say so in the handover; a person decides.\"}"
        exit 0
    fi
    : > "$dir/stop-blocked"
fi
report >&2
exit 2
