# Coding Harness (Semester Project, Stage 1)

A small "Claude Code"-style application written in Python. It takes a bug-fix task,
asks a local LLM (Ollama) what to do, **checks every requested action in application
code**, runs the allowed ones against a disposable copy of the target repository,
and finally runs the checks itself and shows the changed files, the diff and the
test results.

* Target repository: [cosmicpython/code](https://github.com/cosmicpython/code),
  branch `chapter_04_service_layer`, commit `17215904806967ee80a71ce0c6f771932382ed0f`
* Task: [`tasks/fix_negative_qty.json`](tasks/fix_negative_qty.json)

## The bug being fixed

`services.allocate()` → `model.allocate()` → `Batch.allocate()` accepts order lines with a
quantity of zero or less. A negative quantity even *increases* a batch's available stock:
a batch of 10 shows 15 available after allocating `qty=-5`.
The fix must make `model.allocate` raise a new `model.InvalidQuantity` before any batch
changes, so `services.allocate` raises it and does not commit. Only `model.py` and
`services.py` may change.

The acceptance check is in [`acceptance/fix_negative_qty/`](acceptance/fix_negative_qty/).
It lives **outside** the agent's workspace and is mounted read-only into the sandbox.
It fails on the starting commit and must pass afterwards, together with the
repository's existing unit tests (`test_allocate.py`, `test_batches.py`, `test_services.py`).

## Setup (macOS / Linux)

Requirements: Python 3.9+, Git, Docker Desktop (running), [Ollama](https://ollama.com/download).

```bash
git clone https://github.com/GAURI26NAIR/Coding-Harness_Gauri-Nair.git coding-harness && cd coding-harness
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp settings.example.json settings.json        # optional: change model or limits
docker build -t coding-harness-sandbox sandbox/
ollama pull qwen2.5-coder:7b
```

No API keys or secrets are needed. `settings.json` is git-ignored.

## Usage

```bash
python -m harness tasks/fix_negative_qty.json                 # real model, Docker sandbox
python -m harness tasks/fix_negative_qty.json --model qwen3:8b
python -m harness tasks/fix_negative_qty.json --local         # no Docker (NOT contained)
```

The output shows:
1. the disposable workspace and the acceptance check **failing** on the starting code,
2. every model action as `[n/max] tool args -> result`, plus denied actions and retries,
3. the run status and counters, then the changed files, the full diff, and the final
   check results, which the harness runs itself. The model's "done" is never trusted.

## Running the tests

```bash
python -m pytest -q
```

The tests use a **scripted model** (`ScriptedModelClient`), so they need no model,
network or API key. The only exception is `test_bug_fix.py`, which clones the target
repository once and is skipped when offline.

| Required test | Where |
|---|---|
| File tools: read/search/edit, reject paths outside the repo | `tests/test_file_tools.py` |
| Controller: a scripted reply calls the correct tool and gets its result | `tests/test_controller.py` |
| Invalid request: unknown tool or bad arguments give an error and nothing runs | `tests/test_invalid_request.py` |
| Failed command: nonzero exit stays visible and is never reported as passed | `tests/test_failed_command.py` |
| Action limit: a repeating scripted reply stops at the limit | `tests/test_limits.py` |
| Output limit: large output is bounded and marked `OUTPUT SHORTENED` | `tests/test_limits.py` |
| Bug fix: acceptance fails before, passes after, existing tests still pass | `tests/test_bug_fix.py` |

## Architecture

```mermaid
classDiagram
    direction LR
    class CLI { main() print_report() }
    class AgentController { run_task() validate_action() execute() }
    class ModelClient { request_action() }
    class OllamaClient
    class ScriptedModelClient
    class RepositoryTools { list_files() read_file() search() edit_file() write_file() }
    class ExecutionEnvironment { run() }
    class DockerExecution
    class LocalExecution
    class Verification { run_acceptance() run_all() }
    class Limits { max_actions max_denied max_retries max_output_chars command_timeout_s }
    CLI --> AgentController
    CLI --> Verification
    AgentController --> ModelClient
    AgentController --> RepositoryTools
    AgentController --> ExecutionEnvironment
    AgentController --> Limits
    Verification --> ExecutionEnvironment
    ModelClient <|-- OllamaClient
    ModelClient <|-- ScriptedModelClient
    ExecutionEnvironment <|-- DockerExecution
    ExecutionEnvironment <|-- LocalExecution
```

| File | Responsibility |
|---|---|
| `harness/cli.py` | Interface: loads settings and task, prints progress, diff and checks (no core logic) |
| `harness/controller.py` | The agent loop, the tool schema, validation of every model request, and limits |
| `harness/model_client.py` | `OllamaClient` (real model) and `ScriptedModelClient` (tests) |
| `harness/tools.py` | File tools. Path checks (no absolute paths, `..`, symlink escapes or `.git`) and an allowed-edit list |
| `harness/execution.py` | Runs commands in Docker or locally, with timeout, process-group kill and output cap |
| `harness/workspace.py` | Disposable clone at the exact commit, with the remote removed and hooks disabled. Also changed files and diff |
| `harness/verification.py` | Runs the acceptance check and the configured checks against the final code |
| `harness/limits.py` | Limits, counters and output truncation |

### The loop

```mermaid
flowchart LR
    A[Read task and scope] --> B[Ask model for action]
    B --> C{Valid JSON, known tool,<br/>valid args, permitted?}
    C -- no --> D[Count denied/retry,<br/>return error to model]
    D --> E{Limit reached?}
    C -- yes --> F[Run tool or check]
    F --> G[Truncate output,<br/>return result to model]
    G --> E
    E -- no --> B
    E -- yes --> H[Stop safely]
    C -- finish --> I[Final checks by harness<br/>+ changed files + diff]
    H --> I
```

The model must answer with one JSON object, `{"thought", "tool", "args"}`. Ollama's
`format: "json"` mode enforces valid JSON, which works with any local model. Available tools:
`list_files`, `read_file`, `search`, `edit_file` (exact unique replacement), `write_file`,
`run_check` (only check *names* from the task, never arbitrary shell) and `finish`.

## Safety design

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

* `--local` mode runs the repository's tests on the host and is **not** a sandbox. It exists for
  machines without Docker and is labelled with a warning.
* Small local models (7B) sometimes produce an `edit_file` whose `old` text does not match
  exactly, or messy edits. The harness returns the error, and the model can retry within the
  limits. A run can still end as `NOT VERIFIED`. In that case, run it again or use a larger model
  (`--model qwen3:8b`). Each run starts from a fresh copy.
* The newline normalisation can, in rare cases, change an intended literal `\n` in a
  single-line string.
* No repository map, history compression or saved sessions yet. Those are planned for Stage 2.

## Credits

* Target repository: *Architecture Patterns with Python* example code (Percival and Gregory),
  https://github.com/cosmicpython/code
* **AI assistance:** this harness was written with help from Claude (Anthropic), an AI
  assistant. It helped design the architecture and write the code, tests and README. I reviewed,
  ran and tested the code myself.
