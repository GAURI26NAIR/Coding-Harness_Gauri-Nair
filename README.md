# Coding Harness (Semester Project, Stages 1 and 2)

A small "Claude Code"-style application written in Python. It takes a coding task,
asks a local LLM (Ollama) what to do, **checks every requested action in application
code**, runs the allowed ones against a disposable copy of the target repository, and
runs the checks itself. It shows the changed files, the diff and the check results.

**Stage 2** adds repository navigation (symbols, dependencies, Git state), bounded
context (repo map, file selection, compressed history), an edit-test-fix loop with
bounded fix rounds, and **saved sessions** that can be listed, inspected, cancelled
and safely resumed.

* Target project: [cosmicpython/code](https://github.com/cosmicpython/code)
  (`chapter_04_service_layer`, commit `17215904806967ee80a71ce0c6f771932382ed0f`), the
  only entry in [`projects.json`](projects.json), the list of allowed projects.
* Stage 1 task: [`tasks/fix_negative_qty.json`](tasks/fix_negative_qty.json) (bug fix)
* Stage 2 task: [`tasks/add_deallocate.json`](tasks/add_deallocate.json) (feature across modules)

## Tasks

### Stage 1: bug fix
`services.allocate()` → `model.allocate()` → `Batch.allocate()` accepted order lines with a
quantity of zero or less. A negative quantity even *increased* the available stock.
The fix raises `model.InvalidQuantity`. Acceptance check: [`acceptance/fix_negative_qty/`](acceptance/fix_negative_qty/).

### Stage 2 feature: deallocation (cancel an allocation)
This feature changes **two interacting modules**: the domain model (`model.py`) and the service layer
(`services.py`).
* `model.deallocate(line, batches)` finds the batch holding the line, deallocates it and returns
  the batch reference. It raises the new `model.NotAllocated` when no batch holds the line.
* `services.deallocate(line, repo, session)` validates the SKU (`InvalidSku`, same as allocate),
  calls the domain function, and commits only on success.
* **Error cases:** unknown SKU, and a line that is not allocated. Neither one commits.
* **Existing callers** of `allocate` and the `Batch` class are unchanged. The regression tests
  and a protected "existing callers still work" test check this.

Protected checks: [`acceptance/add_deallocate/test_feature.py`](acceptance/add_deallocate/test_feature.py).
They live outside the agent's workspace and are mounted **read-only** at `/acceptance`. On the starting
code they fail for the expected reason, `module 'services' has no attribute 'deallocate'`
(this is asserted by `tests/test_stage2_feature.py`).

The task saves its request, start commit, allowed changes (`model.py`, `services.py`) and checks:

| Check | Command (in the sandbox) |
|---|---|
| `build` | `python -c "import model, services"` |
| `lint` | `pyflakes model.py services.py` (one pre-existing warning in the upstream code is excluded) |
| `unit_tests` | the repository's existing unit tests (regression) |
| `feature_tests` | the protected feature checks in `/acceptance` |

`loop_checks` lists the checks the harness runs itself whenever the model says it has finished.

## Setup (macOS / Linux)

Requirements: Python 3.9+, Git, Docker Desktop (running), [Ollama](https://ollama.com/download).

```bash
git clone https://github.com/GAURI26NAIR/Coding-Harness_Gauri-Nair.git coding-harness && cd coding-harness
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp settings.example.json settings.json        # optional: change model, limits, context size
docker build -t coding-harness-sandbox sandbox/
ollama pull qwen2.5-coder:7b
```

No API keys or secrets are needed. `settings.json`, `sessions/` and `workspaces/` are git-ignored.

**Model settings:** `model` (default `qwen2.5-coder:7b`, override with `--model`), `ollama_host`
(default `http://localhost:11434`), temperature 0, and Ollama's JSON output mode. Any Ollama model
works. `qwen3` models are also an option.

## Usage

```bash
python -m harness projects                           # allowed projects and their tasks
python -m harness start tasks/add_deallocate.json    # start a task as a saved session
python -m harness sessions                           # list saved sessions
python -m harness show <session-id> [--history]      # steps, errors, checks, diff, history
python -m harness cancel <session-id>                # cancel from another terminal (or Ctrl+C)
python -m harness resume <session-id> [--accept]     # safe resume from the last checkpoint
python -m harness tasks/fix_negative_qty.json        # Stage 1 style (same as start)
```
Options for `start`/`resume`: `--model NAME`, `--max-actions N`, `--local` (no Docker, **not contained**).

A run prints: the workspace, the acceptance check **failing** on the starting code, every action as
`[n/max] tool args -> result`, the checks the harness runs whenever the model says "finish", and fix
rounds. At the end it prints the changed files, the diff, the final checks, any **unfinished work**
(failed or unavailable checks, cancelled or stopped runs, uncertain actions) and the session id.

## Running the tests

```bash
python -m pytest -q
```
All tests use a **scripted model** (`ScriptedModelClient`), so they need no model or API key.
`test_bug_fix.py` and `test_stage2_feature.py` clone the target repository once, and are skipped when offline.

| Stage | Required test | Where |
|---|---|---|
| 1 | File tools, path rules | `tests/test_file_tools.py` |
| 1 | Controller calls the correct tool | `tests/test_controller.py` |
| 1 | Invalid request | `tests/test_invalid_request.py` |
| 1 | Failed command stays visible | `tests/test_failed_command.py` |
| 1 | Action limit, output limit | `tests/test_limits.py` |
| 1 | Bug fix (fails before, passes after) | `tests/test_bug_fix.py` |
| 2 | Navigation: modules, symbols, dependencies, Git state | `tests/test_stage2_navigation.py` |
| 2 | Context: file selection, size limit, constraints preserved, untrusted text separate | `tests/test_stage2_context.py` |
| 2 | Session storage reopens after restart | `tests/test_stage2_sessions.py::test_session_reopens_after_restart` |
| 2 | Cancellation during a command (children killed, no late writes) and during a model request | `tests/test_stage2_sessions.py::test_cancel_*` |
| 2 | Safe resume: consumed limits kept, working-copy mismatch, permissions rechecked, uncertain action never replayed | `tests/test_stage2_sessions.py::test_resume_*`, `test_uncertain_*` |
| 2 | Checks and loop: failed check guides the fix, bounded rounds, failures never shown as passed | `tests/test_stage2_fix_loop.py` |
| 2 | Feature across modules: fails before for the expected reason, passes after, regression passes | `tests/test_stage2_feature.py` |

## Architecture

```mermaid
classDiagram
    direction LR
    class CLI { main() print_final() }
    class HarnessApp { projects() start() resume() request_cancel() }
    class AgentController { run_task() validate_action() execute() }
    class ContextManager { build() select_files() summarize() }
    class Navigator { repo_map() find_symbol() find_references() dependencies() git_status() }
    class RepositoryTools { list_files() read_file() search() edit_file() write_file() }
    class ExecutionEnvironment { run() }
    class SessionStore { save() load() list() }
    class Verification { run_acceptance() run_all() }
    class ModelClient { request_action() }
    class CancelToken { cancel() cancelled }
    CLI --> HarnessApp
    HarnessApp --> AgentController
    HarnessApp --> SessionStore
    HarnessApp --> Verification
    AgentController --> ModelClient
    AgentController --> ContextManager
    AgentController --> Navigator
    AgentController --> RepositoryTools
    AgentController --> ExecutionEnvironment
    AgentController --> SessionStore
    AgentController --> CancelToken
    ContextManager --> Navigator
    Navigator --> RepositoryTools
    Verification --> ExecutionEnvironment
    ModelClient <|-- OllamaClient
    ModelClient <|-- ScriptedModelClient
    ExecutionEnvironment <|-- DockerExecution
    ExecutionEnvironment <|-- LocalExecution
```

| File | Responsibility |
|---|---|
| `harness/cli.py` | Interface only: parses commands and prints results |
| `harness/app.py` | Core use cases: allowed projects, start, resume (with safety checks), cancel, final verification |
| `harness/controller.py` | Agent loop, tool schema, validation, limits, edit-test-fix rounds, checkpoints |
| `harness/context.py` | Bounded context: trusted system prompt, repo map, selected files, compressed history |
| `harness/navigation.py` | `ast`-based symbols, references, imports, and Git state |
| `harness/session.py` | Session file, atomic saves, checkpoints, resume checks |
| `harness/cancel.py` | Cancel token (Ctrl+C, flag file, tests) |
| `harness/tools.py` | File tools with path checks, allowed-edit list, syntax guard, no overwrites |
| `harness/execution.py` | Docker or local execution with timeout, cancellation, process-group kill, output cap |
| `harness/workspace.py` | Disposable clone at the exact commit, with the remote removed and hooks disabled |
| `harness/verification.py` | Final checks against the result, with acceptance mounted read-only |
| `harness/model_client.py` | `OllamaClient` and `ScriptedModelClient` |

### The loop (Stage 2)

```mermaid
flowchart TD
    A[Load session: request, scope, checks, history] --> B[Build bounded context]
    B --> C[Ask model - cancellable]
    C --> D{Valid and permitted?}
    D -- no --> E[Count denied/retry, feedback] --> L
    D -- tool --> F[Save pending action if mutating] --> G[Run tool or check - cancellable]
    G --> H[Record result, update checkpoint, clear pending, save] --> L
    D -- finish --> I[Harness runs loop checks]
    I -- all pass --> J[Finished]
    I -- some fail --> K{fix rounds left?}
    K -- yes --> M[Feed failure output back] --> L
    K -- no --> N[Stop: unfinished]
    L{Limits / cancel?} -- ok --> B
    L -- reached --> N
    J --> V[Final verification + diff + unfinished work]
    N --> V
```

**Stopping rule:** the run ends when (a) all loop checks pass after the model says it is finished,
(b) the checks still fail after `max_fix_rounds` (default 3) fix rounds, (c) an action, denied, retry or
repeated-failure limit is reached, or (d) the user cancels.

## Context design

Every model request is rebuilt from the saved history by `ContextManager.build`, within
`context.budget_chars` (default **24,000 characters, about 6k tokens**, set in `settings.json`):

1. **Trusted system message:** rules, tool list, the task request, allowed edits and acceptance checks.
   It is never shortened or dropped, so the scope and acceptance criteria survive any compression.
2. **Repository context (untrusted):** a compact repo map (one line per module with its classes,
   methods and functions, at most 3,000 characters) and the full text of the `selected_files` (default 2)
   most relevant files. Files are scored by request keywords matched against file names, symbol names and
   content, and editable files get a bonus.
3. **History:** the last `recent_full_entries` (default 6) messages verbatim. Older messages are
   compressed to one-line summaries ("you called edit_file on model.py", "earlier result, error ..."), and
   the oldest summaries are dropped with an "N older steps omitted" note if still over budget. If needed,
   the largest recent tool outputs are shortened and marked.

All repository text and tool output is wrapped in `<<<UNTRUSTED ...>>> ... <<<END UNTRUSTED>>>`.
Look-alike markers inside that text are removed, so repository content cannot "close" the block and
pose as instructions.

## Checkpoint and resume design

Sessions are stored in `sessions/<id>/session.json`, rewritten **atomically** (temp file + rename) after
every step. A session holds the request, start commit, allowed edits, checks, status, counters (actions,
denied, retries, failed tool calls), fix rounds, history, steps, errors, latest check results, checkpoint,
pending action, uncertain actions and the final report.

* **Before** a mutating action (`edit_file`, `write_file`, `run_check`), the action is saved as
  `pending_action`. **After** it completes, the result is recorded, the checkpoint (HEAD plus a SHA-256 of
  every file the harness changed) is updated, and `pending_action` is cleared.
* **Cancel** (Ctrl+C or `harness cancel <id>`) stops a model request immediately (the request runs in a
  worker thread), or kills a running command's whole process group or Docker container. The session is
  saved as `cancelled`, and no further actions or writes happen.
* **Resume** first re-checks everything:
  * that the workspace exists and HEAD is still the start commit (*blocking*);
  * that the file hashes equal the checkpoint, so the harness's own edits are intact and nothing else
    changed (*mismatch*);
  * that the task's allowed edits and checks are unchanged and every changed file is still allowed
    (*blocking*);
  * that the action limit is not used up (*blocking*);
  * that there is no leftover `pending_action` (*uncertain*).

  Any problem **pauses** the session. Mismatches and uncertain actions can be accepted with `--accept`
  after inspection. An uncertain action is then recorded as "not replayed", and the model is told its
  effect is unknown. **It is never replayed automatically.** Consumed limits (actions, denied, fix rounds)
  carry over.

## Safety design (unchanged from Stage 1, extended)

* **Disposable copy:** each run clones the target into `workspaces/<task>-<time>/` at the pinned
  commit. The git remote is removed, so push is impossible, and git hooks are disabled. The harness
  has no merge or deploy tools.
* **Contained execution:** checks run in `docker run --rm --network none --memory 512m --cpus 1
  --pids-limit 128 --security-opt no-new-privileges` as a non-root user. Only the workspace is
  mounted. During final verification the workspace is read-only, and the acceptance check is
  mounted read-only at `/acceptance`. No credentials or host files are inside the container.
* **Validation in application code:** unknown tools, missing, extra or non-string arguments,
  non-configured checks, paths outside the workspace and edits to files outside `allowed_edits`
  are all rejected before anything runs.
* **Untrusted input:** model replies are parsed and validated, never executed directly. Tool
  results are labelled "untrusted data" in the prompt.
* **Stopping:** every command has a timeout. On timeout the container is `docker kill`ed and the
  local process group is killed with SIGKILL, so no child processes keep writing.
* **Limits:** action limit, denied-action limit, retry limit for unusable replies, output limit
  (marked `OUTPUT SHORTENED`) and command timeout, all set in `settings.json`.
* **Edit guardrails:** an `edit_file`/`write_file` that would leave a `.py` file with a syntax
  error is rejected and the file is left unchanged. Double-escaped newlines (a literal `\n`
  sent by small models) are converted to real newlines when the text has no real newline.
  Permission problems (outside the repo, file not editable) count as **denied** actions.
  Tool calls that are allowed but fail (for example, `old` text not found) count as **failed
  tool calls**, and the model can retry within the action limit.
* **No overwrites and loop detection:** `write_file` can only create new files, so the model
  cannot wipe an existing file. When `edit_file` text is not found, the error suggests the
  closest real lines. If the model repeats the same failing action 3 times
  (`max_repeated_failures`), the run stops as "stuck".
* **Honest results:** final checks are run by the harness. `FAILED`, `TIMED OUT` and `UNAVAILABLE`
  (for example, Docker is not running) are shown as-is and the overall result is `NOT VERIFIED`.

## Known limits

* `--local` mode runs repository code on the host and is **not** a sandbox. It is only for machines
  without Docker and for the automated tests.
* Navigation is `ast`-based and name-based: it does not resolve dynamic attributes or types.
* File selection is keyword scoring, not embeddings, so a request with unusual wording may select
  less relevant files (the model can still use the navigation tools).
* Context size is measured in characters, not model tokens.
* Small local models (7B) sometimes make imprecise edits. The guardrails (syntax check, no
  overwrite, closest-line hints, loop detection) and the fix loop help, but a run can still end
  `NOT VERIFIED`. In that case, start again, or resume a cancelled or stopped session. A cancelled `run_check` is
  treated as uncertain on resume (it could have changed files), so it needs `--accept`.
* The task description is written as a precise feature request (functions, exceptions and placement are named).

## Credits

* Target repository: *Architecture Patterns with Python* example code (Percival and Gregory),
  https://github.com/cosmicpython/code
* **AI assistance:** this harness was written with help from Claude (Anthropic), an AI assistant.
  It helped design the architecture and write the code, tests and README for Stages 1 and 2. I reviewed,
  ran and tested the code myself, and recorded the real-model runs.
