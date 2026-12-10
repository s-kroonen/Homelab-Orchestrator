# shellcheck shell=bash disable=SC2154,SC2034
# Sourced by the Claude Code hooks (not run by itself). The caller sets $input to the hook's JSON.
#   hook_command   the shell command of a Bash tool call (tool_input.command)
#   hook_paths     the file paths of an edit tool call (file_path, notebook_path), one per line
# Parser: jq when present, else python3, else grep/sed. HOOK_PARSER=jq|python|sed forces one
# (scripts/check hooks runs every case with each parser). All three decode the JSON string escapes
# (\" \\ \n \t), so a command with quotes or backslashes reaches the rules as the shell sees it.

_hook_parser() {
    case "${HOOK_PARSER:-}" in jq|python|sed) echo "$HOOK_PARSER"; return ;; esac
    if command -v jq >/dev/null 2>&1; then echo jq
    elif command -v python3 >/dev/null 2>&1 && python3 -I -c 'import json' >/dev/null 2>&1; then echo python
    else echo sed; fi
}

_hook_unescape() {   # JSON string body on stdin -> text (sed parser only)
    sed -E 's/\\\\/\x01/g; s/\\"/"/g; s/\\n/\n/g; s/\\t/\t/g; s/\\\//\//g; s/\x01/\\/g'
}

hook_command() {
    case "$(_hook_parser)" in
        # jq.exe on Windows ends each output line with CRLF: drop the CR.
        jq)     printf '%s' "$input" | jq -r '.tool_input.command // empty' 2>/dev/null | sed 's/\r$//' ;;
        python) printf '%s' "$input" | python3 -I -c 'import json, sys
sys.stdout.reconfigure(newline="\n")  # Windows: no CR before each newline
try:
    print(json.load(sys.stdin).get("tool_input", {}).get("command") or "", end="")
except Exception:
    pass' 2>/dev/null ;;
        *)      printf '%s' "$input" \
                    | grep -oE '"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -n 1 \
                    | sed -E 's/^"command"[[:space:]]*:[[:space:]]*"//; s/"$//' | _hook_unescape ;;
    esac
}

hook_paths() {
    case "$(_hook_parser)" in
        jq)     printf '%s' "$input" | jq -r '.tool_input | (.file_path, .notebook_path) | select(. != null and . != "")' 2>/dev/null | sed 's/\r$//' ;;
        python) printf '%s' "$input" | python3 -I -c 'import json, sys
sys.stdout.reconfigure(newline="\n")  # Windows: no CR before each newline, or a path ends in \r
try:
    t = json.load(sys.stdin).get("tool_input", {})
    for k in ("file_path", "notebook_path"):
        if t.get(k):
            print(t[k])
except Exception:
    pass' 2>/dev/null ;;
        *)      printf '%s' "$input" \
                    | grep -oE '"(file_path|notebook_path)"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' \
                    | sed -E 's/^"[a-z_]+"[[:space:]]*:[[:space:]]*"//; s/"$//' | _hook_unescape ;;
    esac
}

# --- Shell command analysis (protect-paths.sh, git-policy.sh) -------------------------------------
# A command is read the way the shell reads it: quotes and backslashes decide what is a separator,
# a word or text. Plain bash, no external tools.
#
# hook_split <command>  sets HOOK_SEGS, the simple commands: the text is cut at ; | & ( ) newline and
#                       backticks outside quotes (the operators &> >& >| stay whole, a # starts a
#                       comment). HOOK_SEG_SUB[i] is 1 when the segment holds a command substitution
#                       inside double quotes ($( or a backtick): the quoted text runs as a command.
# hook_words <segment>  sets HOOK_WORDS (the words without quotes), HOOK_WEXP (1 when the word holds
#                       a variable, so its value is unknown), HOOK_REDIRS (the targets of > >> &> >|)
#                       and HOOK_REXP. Input redirects and here-documents are dropped.

_hook_push() {   # uses cur and sub of hook_split
    if [[ "$cur" =~ [^[:space:]] ]]; then HOOK_SEGS+=("$cur"); HOOK_SEG_SUB+=("$sub"); fi
    cur=""; sub=0
}

hook_split() {
    HOOK_SEGS=(); HOOK_SEG_SUB=()
    local s="$1" n="${#1}" i=0 c q="" cur="" sub=0 pv nx
    while (( i < n )); do
        c="${s:i:1}"
        if [[ "$q" == "'" ]]; then
            cur+="$c"; [[ "$c" == "'" ]] && q=""
        elif [[ "$q" == '"' ]]; then
            cur+="$c"
            case "$c" in
                '\') i=$((i + 1)); cur+="${s:i:1}" ;;
                '"') q="" ;;
                '`') sub=1 ;;
                '$') [[ "${s:i+1:1}" == "(" ]] && sub=1 ;;
            esac
        else
            pv=""; (( i > 0 )) && pv="${s:i-1:1}"; nx="${s:i+1:1}"
            case "$c" in
                '\') cur+="$c$nx"; i=$((i + 1)) ;;
                "'"|'"') q="$c"; cur+="$c" ;;
                '#') if [[ -z "$pv" || "$pv" == [[:space:]] || "$pv" == [\;\&\|\(\)] ]]; then
                         while (( i < n )) && [[ "${s:i:1}" != $'\n' ]]; do i=$((i + 1)); done
                         _hook_push
                     else cur+="$c"; fi ;;
                '&') if [[ "$nx" == ">" || "$pv" == ">" ]]; then cur+="$c"; else _hook_push; fi ;;
                '|') if [[ "$pv" == ">" ]]; then cur+="$c"; else _hook_push; fi ;;
                ';'|'('|')'|'`'|$'\n') _hook_push ;;
                *) cur+="$c" ;;
            esac
        fi
        i=$((i + 1))
    done
    _hook_push
}

_hook_flush() {   # uses cur, has, exp, quoted, mode of hook_words
    if (( has )); then
        if [[ "$mode" == out ]]; then HOOK_REDIRS+=("$cur"); HOOK_REXP+=("$exp"); mode=""
        elif [[ "$mode" == in ]]; then mode=""
        else HOOK_WORDS+=("$cur"); HOOK_WEXP+=("$exp"); fi
    fi
    cur=""; has=0; exp=0; quoted=0
}

hook_words() {
    HOOK_WORDS=(); HOOK_WEXP=(); HOOK_REDIRS=(); HOOK_REXP=()
    local s="$1" n="${#1}" i=0 c q="" cur="" has=0 exp=0 quoted=0 mode="" nx
    while (( i < n )); do
        c="${s:i:1}"
        if [[ "$q" == "'" ]]; then
            if [[ "$c" == "'" ]]; then q=""; else cur+="$c"; fi
        elif [[ "$q" == '"' ]]; then
            case "$c" in
                '"') q="" ;;
                '\') nx="${s:i+1:1}"
                     if [[ "$nx" == [\"\\\$\`] ]]; then cur+="$nx"; i=$((i + 1)); else cur+="$c"; fi ;;
                '$'|'`') exp=1; cur+="$c" ;;
                *) cur+="$c" ;;
            esac
        else
            nx="${s:i+1:1}"
            case "$c" in
                '\') cur+="$nx"; has=1; quoted=1; i=$((i + 1)) ;;
                "'") q="'"; has=1; quoted=1 ;;
                '"') q='"'; has=1; quoted=1 ;;
                '$'|'`') exp=1; cur+="$c"; has=1 ;;
                ' '|$'\t'|$'\r') _hook_flush ;;
                '>'|'&')
                    if [[ "$c" == "&" && "$nx" != ">" ]]; then cur+="$c"; has=1
                    else
                        # a file descriptor number before the operator (2>file) is not a word
                        if (( has )) && [[ "$cur" =~ ^[0-9]+$ ]] && (( ! quoted )); then cur=""; has=0; fi
                        _hook_flush
                        [[ "$c" == "&" ]] && i=$((i + 1))
                        if [[ "${s:i+1:1}" == ">" ]]; then i=$((i + 1)); fi
                        if [[ "${s:i+1:1}" == "|" ]]; then i=$((i + 1)); fi
                        if [[ "${s:i+1:1}" == "&" ]]; then
                            # >&2 and >&- duplicate a descriptor; >&file writes the file
                            if [[ "${s:i+2:1}" == [0-9-] ]]; then i=$((i + 2)); else i=$((i + 1)); mode=out; fi
                        else mode=out; fi
                    fi ;;
                '<') _hook_flush
                     while [[ "${s:i+1:1}" == [\<\>\-] ]]; do i=$((i + 1)); done
                     mode=in ;;
                *) cur+="$c"; has=1 ;;
            esac
        fi
        i=$((i + 1))
    done
    _hook_flush
}

# hook_rel <path> <root> [<physical root>]  prints the path relative to the project root, with . and
# .. folded; returns 1 for a path outside the project (another absolute path, ~). A leading .. is
# dropped: the command may have changed into a subfolder first, so ../scripts/x is read as scripts/x.
hook_rel() {
    local p="${1//\\//}" root="$2" rroot="${3:-}" part out=() parts
    case "$p" in \~|\~/*) return 1 ;; esac
    if [[ "$p" == /* || "$p" =~ ^[A-Za-z]:/ ]]; then
        if [[ "$p" == "$root"/* ]]; then p="${p#"$root"/}"
        elif [[ -n "$rroot" && "$p" == "$rroot"/* ]]; then p="${p#"$rroot"/}"
        else return 1; fi
    fi
    IFS=/ read -ra parts <<<"$p"
    for part in "${parts[@]}"; do
        case "$part" in
            ''|.) ;;
            ..) (( ${#out[@]} )) && unset 'out[${#out[@]}-1]' ;;
            *) out+=("$part") ;;
        esac
    done
    local IFS=/; printf '%s' "${out[*]}"
}

# hook_is_config_read <segment> <1 when the segment holds a command substitution in quotes>: true for a
# `git config` command that only reads: --get, --get-all, --get-regexp, --list, -l, `get`, `list`, or
# --show-origin / --show-scope with at most one key. Its text (a hooks-path key in a pattern) is not
# a command. Any write form (a key and a value, --unset, --add, --edit, set, unset) is not a read.
hook_is_config_read() {
    [[ "$2" == 1 ]] && return 1
    hook_words "$1"
    local n="${#HOOK_WORDS[@]}" i=1 j w reads=false shows=false first="" pos=0
    [[ "${HOOK_WORDS[0]:-}" == git ]] || return 1
    while (( i < n )); do
        case "${HOOK_WORDS[i]}" in -C|-c) i=$((i + 2)) ;; -*) i=$((i + 1)) ;; *) break ;; esac
    done
    [[ "${HOOK_WORDS[i]:-}" == config ]] || return 1
    for (( j = i + 1; j < n; j++ )); do
        w="${HOOK_WORDS[j]}"
        case "$w" in
            --get|--get-all|--get-regexp|--get-urlmatch|--list|-l) reads=true ;;
            --show-origin|--show-scope) shows=true ;;
            --add|--replace-all|--unset|--unset-all|--edit|-e|--rename-section|--remove-section|--set) return 1 ;;
            -*) ;;
            *) pos=$((pos + 1)); [[ -z "$first" ]] && first="$w" ;;
        esac
    done
    case "$first" in get|list) return 0 ;; set|unset|edit|rename-section|remove-section|add|replace-all) return 1 ;; esac
    $reads && return 0
    $shows && (( pos <= 1 )) && return 0
    return 1
}

# hook_drop_config_reads <command>  sets HOOK_REST to the command without its git config read segments
# and HOOK_DROPPED to 1 when it removed one.
hook_drop_config_reads() {
    HOOK_REST="$1"; HOOK_DROPPED=0
    local segs=() sub=() kept=() i
    hook_split "$1"
    segs=("${HOOK_SEGS[@]}"); sub=("${HOOK_SEG_SUB[@]}")
    for i in "${!segs[@]}"; do
        if hook_is_config_read "${segs[i]}" "${sub[i]}"; then HOOK_DROPPED=1; else kept+=("${segs[i]}"); fi
    done
    (( HOOK_DROPPED )) || return 0
    HOOK_REST=""
    for i in "${kept[@]}"; do HOOK_REST+="$i ; "; done
}

# hook_gh_api_write <command>  returns 0 and sets HOOK_WHY when a `gh api` call writes to an endpoint
# that carries a rule of the standard: merges, labels, releases, refs and tags, file contents, reviews,
# rulesets, branch protection, secrets, environments, collaborators, webhooks. A call writes when its
# method is PUT, POST, PATCH or DELETE, or when it has a field (-f, -F, --field, --raw-field, --input)
# and no -X GET: gh sends a request with fields as POST. Reads, and writes elsewhere (creating an
# issue, a PR or a comment), pass. GraphQL mutations of the same class are read from the text.
hook_gh_api_write() {
    local segs=() sub=() i j n w method="" fields=0 endpoint="" names=() v
    local endpoints='(^|/)pulls/[^/]+/merge(/|$)|(^|/)merges(/|$)|(^|/)labels(/|$)|(^|/)issues/[^/]+/labels(/|$)|(^|/)releases(/|$)|(^|/)git/(refs|tags)(/|$)|(^|/)contents/|(^|/)pulls/[^/]+/reviews(/|$)|(^|/)rulesets(/|$)|(^|/)branches/.+/protection(/|$)|(^|/)actions/secrets(/|$)|(^|/)environments(/|$)|(^|/)collaborators(/|$)|(^|/)hooks(/|$)'
    local mutations='(mergePullRequest|enablePullRequestAutoMerge|addLabelsToLabelable|removeLabelsFromLabelable|createLabel|updateLabel|deleteLabel|createRef|updateRef|deleteRef|createCommitOnBranch|addPullRequestReview|submitPullRequestReview|createRelease|deleteRelease|createRuleset|updateRuleset)'
    hook_split "$1"
    segs=("${HOOK_SEGS[@]}"); sub=("${HOOK_SEG_SUB[@]}")
    for i in "${!segs[@]}"; do
        hook_words "${segs[i]}"
        n="${#HOOK_WORDS[@]}"; j=0
        while (( j < n )) && [[ "${HOOK_WORDS[j]}" == [A-Za-z_]*=* ]]; do j=$((j + 1)); done
        # a shell with -c: the quoted text is a command line of its own
        if [[ "${HOOK_WORDS[j]:-}" =~ ^(bash|sh|zsh|dash|ksh)$ ]]; then
            for (( w = j + 1; w < n; w++ )); do
                if [[ "${HOOK_WORDS[w]}" =~ ^-[A-Za-z]*c$ ]]; then
                    v="${HOOK_WORDS[w+1]:-}"
                    if [[ -n "$v" ]] && hook_gh_api_write "$v"; then return 0; fi
                    break
                fi
            done
            hook_words "${segs[i]}"
            continue
        fi
        [[ "${HOOK_WORDS[j]:-}" == gh && "${HOOK_WORDS[j+1]:-}" == api ]] || continue
        method=""; fields=0; endpoint=""; names=()
        for (( j = j + 2; j < n; j++ )); do
            w="${HOOK_WORDS[j]}"
            case "$w" in
                -X|--method) j=$((j + 1)); method="${HOOK_WORDS[j]:-}" ;;
                --method=*) method="${w#*=}" ;;
                -X?*) method="${w#-X}" ;;
                -f|-F|--field|--raw-field) fields=1; j=$((j + 1)); v="${HOOK_WORDS[j]:-}"; names+=("${v%%=*}") ;;
                --field=*|--raw-field=*) fields=1; v="${w#*=}"; names+=("${v%%=*}") ;;
                -f?*|-F?*) fields=1; v="${w:2}"; names+=("${v%%=*}") ;;
                --input) fields=1; j=$((j + 1)) ;;
                --input=*) fields=1 ;;
                -H|--header|-q|--jq|-t|--template|--hostname|--cache|-p|--preview) j=$((j + 1)) ;;
                -*) ;;
                *) [[ -n "$endpoint" ]] || endpoint="$w" ;;
            esac
        done
        endpoint="${endpoint%%\?*}"
        # graphql: a mutation of the protected class is a write whatever the endpoint rules say
        if [[ "$endpoint" == graphql ]]; then
            if [[ "${segs[i]}" =~ $mutations ]]; then HOOK_WHY="a GraphQL mutation (${BASH_REMATCH[1]})"; return 0; fi
            continue
        fi
        method="${method^^}"
        if [[ -z "$method" ]]; then (( fields )) && method=POST || method=GET; fi
        [[ "$method" == PUT || "$method" == POST || "$method" == PATCH || "$method" == DELETE ]] || continue
        if [[ "$endpoint" =~ $endpoints ]]; then HOOK_WHY="$method $endpoint"; return 0; fi
        # labels set through the issue or pull request itself
        if [[ "$endpoint" =~ (^|/)(issues|pulls)/[0-9]+$ ]]; then
            for v in "${names[@]}"; do
                if [[ "$v" == labels || "$v" == labels\[* ]]; then HOOK_WHY="$method $endpoint with the field $v (labels)"; return 0; fi
            done
        fi
    done
    return 1
}
