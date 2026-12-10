#!/usr/bin/env bash
#
# Claude Code PreToolUse hook: blocks an agent's changes to guardrail files (listed in .guardrails).
# Exit 2 blocks the tool call and shows stderr to the agent. Edit tools are checked by path; shell
# commands are checked when they write and name a guardrail path. Best effort for the shell: the
# binding gate is CI (guardrails check) plus a protected branch. Needs bash, grep and sed (jq or
# python3 when present, see parse-input.sh).

# shellcheck disable=SC2034  # read by the sourced parse-input.sh
input="$(cat)"
# shellcheck source=parse-input.sh
source "$(dirname "${BASH_SOURCE[0]}")/parse-input.sh" || { echo "Blocked: .claude/hooks/parse-input.sh is missing." >&2; exit 2; }
root="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
list="$root/.guardrails"
[[ -f "$list" ]] || exit 0

mapfile -t patterns < <(grep -vE '^[[:space:]]*(#|$)' "$list" | tr -d '\r')
patterns+=('^\.git/dev-standard(/|$)')   # the state of guardrail-watch.sh
msg="is a guardrail file (.guardrails): only a human maintainer changes it. Don't work around this; describe the change you need in your handover or PR."

# --- Auto-memory ----------------------------------------------------------------------------------
# Claude Code keeps notes of a project in <config dir>/projects/<project>/memory/ (MEMORY.md and the
# files it links) and loads them into every new session. Notes are not settings: an agent may write
# Markdown files there, for this project only. Enforcement stays in the hooks and in CI, so a note
# cannot switch a guardrail off. <project> is the repository root (the main one for a worktree) with
# every character outside A-Z, a-z and 0-9 replaced by -, or CLAUDE_CODE_PROJECT_DIR_NAME beside
# CLAUDE_CONFIG_DIR (docs: memory.md "Storage location", sessions.md "Name the project directory
# yourself"). A name over 200 characters is cut and gets a hash that this hook cannot compute; then
# every project's memory folder under the config dir is allowed, Markdown files only.
memory_name() {   # prints <project>; returns 1 when it cannot be derived
    local n="${CLAUDE_CODE_PROJECT_DIR_NAME:-}" common top
    if [[ -n "${CLAUDE_CONFIG_DIR:-}" && "$n" =~ ^[A-Za-z0-9_-]{1,64}$ && ! "${n,,}" =~ ^(con|prn|aux|nul|com[0-9]|lpt[0-9])$ ]]; then
        printf '%s' "$n"; return 0
    fi
    common="$(git -C "$root" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
    if [[ "$common" == */.git ]]; then top="${common%/.git}"
    else top="$(git -C "$root" rev-parse --path-format=absolute --show-toplevel 2>/dev/null)"; fi
    [[ -n "$top" ]] || top="$root"
    n="${top//[^A-Za-z0-9]/-}"
    (( ${#n} <= 200 )) || return 1
    printf '%s' "$n"
}
memory_note() {   # <path, forward slashes>: a Markdown file in this project's memory folder
    local p="$1" roots=() r name base rest seg
    [[ "$p" == *.md ]] || return 1
    [[ "/$p/" != */../* ]] || return 1
    roots+=("${CLAUDE_CONFIG_DIR:-$HOME/.claude}")
    [[ -n "${CLAUDE_CODE_REMOTE_MEMORY_DIR:-}" ]] && roots+=("$CLAUDE_CODE_REMOTE_MEMORY_DIR")
    if command -v cygpath >/dev/null 2>&1; then roots+=("$(cygpath -m "${roots[0]}" 2>/dev/null)"); fi
    case "$OSTYPE" in msys*|cygwin*|win32*) shopt -s nocasematch ;; esac
    if name="$(memory_name)"; then
        for r in "${roots[@]}"; do
            [[ -n "$r" ]] || continue
            base="${r%/}/projects/$name/memory/"
            [[ "$p" == "$base"?* ]] && { shopt -u nocasematch; return 0; }
        done
    else
        for r in "${roots[@]}"; do
            [[ -n "$r" && "$p" == "${r%/}/projects/"?* ]] || continue
            rest="${p#"${r%/}"/projects/}"; seg="${rest%%/*}"
            [[ -n "$seg" && "$rest" == "$seg"/memory/?* ]] && { shopt -u nocasematch; return 0; }
        done
    fi
    shopt -u nocasematch
    return 1
}

# --- Edit tools: "file_path" / "notebook_path" ----------------------------------------------------
while IFS= read -r path; do
    [[ -z "$path" ]] && continue
    path="${path//\\//}"              # Windows paths: backslashes to slashes
    memory_note "$path" && continue
    case "$path" in
        */.claude/settings*.json|*/.claude/hooks/*|~/.claude/*|"$HOME"/.claude/*)
            [[ "$path" == "$root"/* ]] || { echo "Blocked: $path is Claude Code configuration outside this project (user or global settings). Agents never change it." >&2; exit 2; } ;;
    esac
    rel="${path#"$root"/}"
    rel="${rel#./}"
    for p in "${patterns[@]}"; do
        if [[ "$rel" =~ $p ]]; then
            echo "Blocked: $rel $msg" >&2
            exit 2
        fi
    done
done < <(hook_paths)

# --- Shell: a writing command that names a guardrail path -----------------------------------------
cmd="$(hook_command)"
[[ -z "$cmd" ]] && exit 0

# Reading secret files from the shell (the Read-tool deny rules don't cover cat, grep, source, ...).
if grep -qE -- '(^|[[:space:];&|(])(cat|less|more|head|tail|grep|rg|awk|sed|source|\.|bat|xxd|strings|base64|cp|scp|curl|python[0-9.]*|node)[[:space:]]([^|;&]*[[:space:]/"'"'"'])?\.env(\.[A-Za-z0-9_-]+)?([[:space:]"'"'"';|&)]|$)' <<<"$cmd" \
   && ! grep -qE -- '\.env\.example' <<<"$cmd"; then
    echo "Blocked: reading .env files is not allowed for agents. Ask the owner for the value you need, or use .env.example." >&2
    exit 2
fi
# Claude Code configuration outside the project (user settings, hooks): never written by an agent.
if grep -qE -- '(~|\$HOME|/root|/home/[^/]+|/Users/[^/]+)/\.claude/' <<<"$cmd"; then
    echo "Blocked: this command touches Claude Code configuration outside the project. Agents never change it." >&2
    exit 2
fi

# --- Shell writes ---------------------------------------------------------------------------------
# The command is split into simple commands (parse-input.sh) and each one is read for what it writes:
#   - a redirect (> >> &> >|) and tee: the target;
#   - cp: the last path (or -t DIR); mv, rm, truncate, chmod, ln, install, unlink: every path;
#     dd: of=PATH; sed with an in-place option (-i, -i.bak, -ni, --in-place): every path;
#   - git checkout, restore, rm, mv, apply, stash, reset: every path.
# A path counts when it is a guardrail file relative to the project root: a path in another folder
# (a scratch file, /tmp) is fine, and the text of a command that only reads is not a write.
# What the words cannot show is read as text, as strictly as before: a shell, interpreter or wrapper
# started with -c, -e or a script on stdin (bash -c, python3 -c, node -e), eval, xargs, env, sudo,
# awk, and quoted text with a command substitution. A write there that names a guardrail path is
# blocked. A script that writes without naming the path is invisible to this hook; guardrail-watch.sh
# and CI catch it.
rroot="$(cd "$root" 2>/dev/null && pwd -P)"
deny_write() { echo "Blocked: this command writes to $1, which $msg Reading it (cat, grep, git diff) is fine." >&2; exit 2; }

path_guarded() {   # <path as written in the command>
    local rel p; rel="$(hook_rel "$1" "$root" "$rroot")" || return 1
    [[ -n "$rel" ]] || return 1
    for p in "${patterns[@]}"; do
        [[ "$rel" =~ $p || "$rel/" =~ $p ]] && return 0
    done
    return 1
}

# The old text rule: a writing command anywhere in the text and a guardrail path anywhere in the text.
writes='(>|(^|[^[:alnum:]_-])(python[0-9.]*|node|perl|ruby|deno|bun|php)[[:space:]]+(-[[:alnum:]]*[ce]|--eval|-)([[:space:]]|$)|(^|[^[:alnum:]_-])(tee|rm|mv|cp|truncate|chmod|ln|install|dd|unlink)([[:space:]]|$)|(^|[^[:alnum:]_-])(sed|perl)[[:space:]]([^|;&]*[[:space:]])?(-[[:alnum:]]*i|--in-place)|(^|[^[:alnum:]_-])git[[:space:]][^|;&]*(checkout|restore|rm|mv|apply|stash|reset)([[:space:]]|$))'
text_names_guardrail() {   # <text>
    local p core
    for p in "${patterns[@]}"; do
        core="${p#^}"; core="${core%\$}"
        # A directory pattern (trailing slash) also matches the bare directory name: rm -rf .vale
        if [[ "$core" == */ ]]; then core="${core%/}(/|[[:space:]\"';|&)]|\$)"; fi
        grep -qE -- "(^|[[:space:]\"'=:(<>]|\./|/)${core}" <<<"$1" && return 0
    done
    return 1
}
text_writes_guardrail() {   # <text>: redirects to /dev/null or another stream are not writes
    local scan; scan="$(sed -E 's#[0-9]*>>?[[:space:]]*/dev/null##g; s#[0-9]*>&[0-9]+##g' <<<"$1")"
    grep -qE -- "$writes" <<<"$scan" && text_names_guardrail "$scan"
}

# A word with a variable (rm "$F", > $OUT) hides its value: the command is read as text for the words
# the other commands pass on (assignments, arguments), but not for the commands themselves, so that
# scripts/check commit-msg "$MSG" stays fine.
expansion_names_guardrail() {
    local i j w
    hook_split "$cmd"
    for i in "${!HOOK_SEGS[@]}"; do
        hook_words "${HOOK_SEGS[i]}"
        for j in "${!HOOK_WORDS[@]}"; do
            w="${HOOK_WORDS[j]}"
            [[ "$w" =~ ^[A-Za-z_][A-Za-z0-9_]*=(.*)$ ]] && w="${BASH_REMATCH[1]}"
            [[ $j -eq 0 && "${HOOK_WORDS[j]}" != *=* ]] && continue
            path_guarded "$w" && return 0
        done
    done
    return 1
}
expansion_hit=0
if [[ "$cmd" == *'$'* ]]; then expansion_names_guardrail && expansion_hit=1; fi

check_path() {   # <path> <1 when it holds a variable>
    if [[ "$2" == 1 ]]; then (( expansion_hit )) && deny_write "a path from a variable, set in this command to a path"; return 0; fi
    path_guarded "$1" && deny_write "$1"
}

check_segment() {   # <segment> <1 when it holds a command substitution in double quotes>
    local seg="$1" i w base idx=0 n target="" cmdw="" sub="" x opts=() args=() inplace=false
    if [[ "$2" == 1 ]] && text_writes_guardrail "$seg"; then
        echo "Blocked: this command may write to a path that $msg Reading it (cat, grep, git diff) is fine." >&2; exit 2
    fi
    hook_words "$seg"
    for i in "${!HOOK_REDIRS[@]}"; do
        w="${HOOK_REDIRS[i]}"
        [[ "$w" == /dev/null || "$w" == /dev/std* || "$w" == /dev/fd/* || "$w" == /dev/tty ]] && continue
        check_path "$w" "${HOOK_REXP[i]}"
    done
    n="${#HOOK_WORDS[@]}"
    while (( idx < n )); do
        w="${HOOK_WORDS[idx]}"
        case "$w" in
            [A-Za-z_]*=*|'!'|'{'|'}'|if|then|else|elif|do|while|until|time) idx=$((idx + 1)) ;;
            *) break ;;
        esac
    done
    (( idx < n )) || return 0
    cmdw="${HOOK_WORDS[idx]}"; base="${cmdw##*/}"
    # Commands that run text: the conservative text rule applies to the whole segment.
    local text=false
    case "$base" in
        env|sudo|doas|nohup|nice|ionice|timeout|command|builtin|exec|xargs|stdbuf|setsid|unshare|watch|eval|awk|gawk|mawk|nawk) text=true ;;
        bash|sh|zsh|dash|ksh|fish|python|python[0-9]*|node|perl|ruby|deno|bun|php|lua)
            for x in "${HOOK_WORDS[@]:idx+1}"; do
                [[ "$x" == - || "$x" == --eval || "$x" == --command || "$x" =~ ^-[A-Za-z]*[ce]$ ]] && text=true
            done ;;
    esac
    if $text; then
        if text_writes_guardrail "$seg"; then
            echo "Blocked: this command may write to a path that $msg Reading it (cat, grep, git diff) is fine." >&2; exit 2
        fi
        return 0
    fi
    # Words after the command: options and path arguments.
    local tflag=false
    for (( i = idx + 1; i < n; i++ )); do
        x="${HOOK_WORDS[i]}"
        if $tflag; then target="$x"; tflag=false; continue; fi
        case "$x" in
            -t) tflag=true ;;
            --target-directory=*) target="${x#*=}" ;;
            --in-place|--in-place=*) inplace=true ;;
            -[A-Za-z]*) opts+=("$x"); [[ "$base" == sed && "$x" =~ ^-[A-Za-z]*i ]] && inplace=true ;;
            -*) opts+=("$x") ;;
            *) args+=("$i") ;;
        esac
    done
    case "$base" in
        tee|mv|rm|unlink|truncate|chmod|ln|install)
            for i in "${args[@]}"; do check_path "${HOOK_WORDS[i]}" "${HOOK_WEXP[i]}"; done
            [[ -n "$target" ]] && check_path "$target" 0 ;;
        cp)
            [[ -n "$target" ]] && check_path "$target" 0
            if (( ${#args[@]} )); then i="${args[-1]}"; check_path "${HOOK_WORDS[i]}" "${HOOK_WEXP[i]}"; fi ;;
        dd)
            for i in "${args[@]}"; do [[ "${HOOK_WORDS[i]}" == of=* ]] && check_path "${HOOK_WORDS[i]#of=}" "${HOOK_WEXP[i]}"; done ;;
        sed)
            if $inplace; then for i in "${args[@]}"; do check_path "${HOOK_WORDS[i]}" "${HOOK_WEXP[i]}"; done; fi ;;
        git)
            # the subcommand: after git, skipping -C <dir>, -c <key=value> and other options
            local skip=false
            for (( i = idx + 1; i < n; i++ )); do
                x="${HOOK_WORDS[i]}"
                if $skip; then skip=false; continue; fi
                case "$x" in
                    -C|-c|--git-dir|--work-tree|--namespace) skip=true ;;
                    -*) ;;
                    *) sub="$x"; break ;;
                esac
            done
            case "$sub" in
                checkout|restore|rm|mv|apply|stash|reset)
                    for (( i++; i < n; i++ )); do
                        x="${HOOK_WORDS[i]}"; [[ "$x" == -* ]] && continue
                        check_path "$x" "${HOOK_WEXP[i]}"
                    done ;;
            esac ;;
    esac
    return 0
}

hook_split "$cmd"
segs=("${HOOK_SEGS[@]}"); segsub=("${HOOK_SEG_SUB[@]}")
for i in "${!segs[@]}"; do check_segment "${segs[i]}" "${segsub[i]}"; done
exit 0
