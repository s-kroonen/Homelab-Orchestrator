#!/usr/bin/env bash
#
# Claude Code PostToolUse hook: formats the file the agent just wrote or edited, so the agent sees
# formatted code right away (and the `format` check at the end finds nothing to complain about).
# FORMAT_FILE_CMD in check.config or project.config, with {file} for the path (empty or "none": does nothing).
# FORMAT_FILE_GLOB lists the file names (patterns, e.g. "*.py *.pyi") the command runs on: a Dockerfile
# or a YAML file in a Python project is not the formatter's business. Empty: every file.
# Never blocks: a formatter that fails or is missing is reported on stderr and the edit stands.
# Afterwards lint-file.sh runs on the same input (sequentially: the lint reads the formatted file).

shopt -u patsub_replacement 2>/dev/null
input="$(cat)"
here="$(dirname "${BASH_SOURCE[0]}")"
# shellcheck source=parse-input.sh
source "$here/parse-input.sh" || exit 0
root="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
[[ -f "$root/check.config" ]] || exit 0

{ IFS= read -r cmd_tpl; IFS= read -r glob; } < <(bash -c 'cd "$1" && source ./check.config 2>/dev/null; [[ -f project.config ]] && source ./project.config 2>/dev/null; printf "%s\n%s\n" "${FORMAT_FILE_CMD:-}" "${FORMAT_FILE_GLOB:-}"' _ "$root")
read -r -a patterns <<<"$glob"   # read -a does not expand the patterns against the file system
matches_glob() { # <path>: true without patterns, else when the file name matches one
    local name="${1##*/}" p
    [[ ${#patterns[@]} -eq 0 ]] && return 0
    # shellcheck disable=SC2053  # a glob match is the point
    for p in "${patterns[@]}"; do [[ "$name" == $p ]] && return 0; done
    return 1
}
if [[ -n "$cmd_tpl" && "$cmd_tpl" != none ]]; then
    while IFS= read -r path; do
        [[ -z "$path" ]] && continue
        path="${path//\\//}"
        [[ "$path" == "$root"/* && -f "$path" ]] || continue
        rel="${path#"$root"/}"
        # Planted problems, throwaway code and generated tooling are not ours to reformat.
        [[ "$rel" =~ ^(tests/(quality|security)-canary|spikes|\.specify|\.claude|\.opengrep|node_modules|\.tools)/ ]] && continue
        matches_glob "$rel" || continue
        (cd "$root" && bash -c "${cmd_tpl//\{file\}/$(printf '%q' "$rel")}") >/dev/null 2>&1 \
            || echo "format-file: '$cmd_tpl' failed for $rel (the format check will say what is wrong)" >&2
    done < <(hook_paths)
fi

[[ -f "$here/lint-file.sh" ]] || exit 0
bash "$here/lint-file.sh" <<<"$input"
exit $?
