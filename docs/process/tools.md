# Tools and platforms

`scripts/check` runs security and documentation tools. Each tool runs from a binary when one is
installed, and otherwise from its pinned container image. This page lists what runs where, what a
platform needs, and what each "could not run" message means.

## Which tool runs where

| Tool | Used by | Linux x86_64 | Windows (Git Bash) | macOS | Docker image |
|---|---|---|---|---|---|
| gitleaks | `secrets`, staged secrets in `fast` | binary | binary | Homebrew | yes |
| trivy | `deps`, `licenses`, `config`, `image` | binary | binary | Homebrew | yes |
| osv-scanner | malicious-package gate, `deps-report` | binary | binary | Homebrew | yes |
| opengrep | `sast`, `canary` | binary | binary | Homebrew | none |
| vale | `docs`, `pr-text`, the writing hook | binary | binary | Homebrew | none |
| lefthook | git hooks | binary | binary | Homebrew | none |

`scripts/install-tools` downloads the pinned binaries into `.tools/bin` (git-ignored) and verifies
each download against the checksum in `check.config`. `scripts/check` puts `.tools/bin` first on
`PATH`.

## How `scripts/setup` decides

1. On Linux x86_64 and in Git Bash on Windows x86_64, `scripts/install-tools` installs the
   binaries. On macOS nothing is downloaded: Homebrew or Docker provides the tools.
2. On Windows, a tool that fails to download or to verify is reported and skipped. Setup goes on.
3. `lefthook install` sets up the git hooks when the lefthook binary is on `PATH` or in
   `.tools/bin`.
4. Setup prints one line per scanner: `runs natively`, `runs through Docker` or `NOT available`.

At check time the order is the same for every scanner: a binary on `PATH` first, then the pinned
container image when Docker is running, otherwise the stage skips locally (exit 127) and fails in
CI.

## Requirements per platform

- **Linux, WSL, CI runners:** Git, Bash, curl. `scripts/setup` installs everything. Docker is
  optional.
- **Windows:** Git for Windows. Run the scripts in Git Bash (`bash scripts/setup`); Claude Code on
  Windows runs hooks in Git Bash. Docker Desktop with the Linux engine is optional and gives
  gitleaks, trivy and osv-scanner a fallback. There are no PowerShell versions of the scripts.
  Run `copier copy` and `copier update` from Git Bash too: their tasks call `bash`, and from
  PowerShell that name often finds the WSL bash; the tasks then stop with a message.
  `.gitattributes` keeps the checkout in LF although Git for Windows sets `core.autocrlf=true`; an
  editor that saves a file with CRLF changes only the working copy, and git stores LF.
- **macOS:** Homebrew for the tools (`brew install gitleaks trivy osv-scanner opengrep lefthook
  vale`), or Docker for gitleaks, trivy and osv-scanner. opengrep, vale and lefthook have no image.

## The Docker fallback from Git Bash

Git Bash rewrites an argument that starts with `/` into a Windows path, so `-w /scan` would reach
Docker as `C:/Program Files/Git/scan`. `scripts/check` runs `docker run` with `MSYS_NO_PATHCONV=1`
and `MSYS2_ARG_CONV_EXCL=*`, passes the project path in Windows form to `-v`, and sets
`safe.directory` for gitleaks so git accepts the mount.

A git worktree has a `.git` file that names a directory outside the project. On Linux the fallback
mounts that directory at the same path. In Git Bash it cannot, and the stage says so: install the
tool natively with `scripts/setup`, or run from the main checkout.

GitHub's Windows runners have no Linux containers, so CI does not run this path. A person checks it
on a machine with Docker Desktop:

```bash
scripts/check fast 2>&1 | tail -n 20
```

Run it in a project without `.tools/bin`, so that Docker serves gitleaks.

## What protects the guardrail files

Three layers keep an agent away from the files in `.guardrails`:

| Layer | Catches | Where it runs |
|---|---|---|
| `protect-paths.sh` (PreToolUse) | Edit and Write by path; shell commands whose words write a guardrail path | every Claude Code surface that runs hooks |
| Sandbox `denyWrite` (`.claude/settings.json`) | every write of a Bash command, whatever the command text | Linux, macOS and WSL; not on native Windows, and not in every cloud session |
| `guardrail-watch.sh` (SessionStart, UserPromptSubmit, PostToolUse on Bash, Stop) | a guardrail file that changed, appeared or disappeared between two calls, by any route | everywhere the hooks run |

`sandbox.failIfUnavailable` stays `false`: native Windows has no sandbox, and `true` would stop the
session there. Where the sandbox is missing, the command-text rule of `protect-paths.sh` and
`guardrail-watch.sh` remain, and the CI job `guardrails` is the binding gate: it fails a PR that
changes a guardrail file without the label `guardrail-change`.

`guardrail-watch.sh` keeps its state in `.git/dev-standard/` (a guardrail path itself). A determined
script can still rewrite that folder; the hook catches the usual routes (a generated script, `make`,
an interpreter, a git command), and CI catches the rest. A person's edit between two prompts becomes
the new state at the next prompt.

## "Could not run" messages

A stage reports a finding when the tool exits with 1. Any other failure reads:

```text
FAIL <stage>: <tool> could not run (exit <n>), not a finding
```

The stage still fails, because a scan that did not run proves nothing. The last lines of the tool's
output follow, then a hint.

| Exit | Meaning | Action |
|---|---|---|
| 125, 126 | Docker did not start the container: Docker is stopped, the image is missing, or the call is invalid | Start Docker, check the network for the image pull, read the lines above |
| 127 | The tool is not installed and Docker is not available | Run `scripts/setup`, or start Docker. Locally the stage skips; in CI it fails |
| 2 and higher | The tool stopped with an error: a bad flag, an unreadable path, a failed network call | Read the tool's output above the message |

A tool inside a container that exits with 1 for an error (a missing path, for example) reads as a
finding. The output above the failure tells the two apart.
