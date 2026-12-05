# Team agent guide: acting through studio scripts

Every team agent acts on the pipeline by writing a short Python script against the studio API and running it.
This is the Code Mode pattern: tools become a typed API, the model writes code that chains calls, and the code runs
in a sandbox that reaches tools only through the host.

Sources (read 2026-11-23):

- Claude Code Code Mode: https://code.claude.com/docs/en/code-mode.md
- Cloudflare Code Mode: https://blog.cloudflare.com/code-mode/ and https://developers.cloudflare.com/agents/tools/codemode/

## Two layers

| Layer | What runs | Where |
|---|---|---|
| Claude Code Code Mode | You write JavaScript that makes several Claude Code tool calls (Bash, Read, Edit) in one step | Your pane |
| Studio harness | You write a Python `main(api)` script; each `api.<group>.<op>` call runs on the host | `python -m studio run` |

Claude Code runs your JavaScript; one of its Bash calls runs the studio script. Each Claude Code tool call still
passes the deny/ask permission rules and PreToolUse hooks. The studio sandbox has no network and no host
environment, so keys stay in the host; the host validates every op input and output against its schema.

## Procedure

1. **Start with Code Mode on.** Your pane is launched by `team/launch.sh` with
   `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`. Resume a session only with the variable still set to 1;
   `claude --resume` refuses a Code Mode session otherwise. Code Mode works in the interactive terminal only.
2. **Discover.** Find the op, then read its signature:
   ```
   .venv/bin/python -m studio search edit step
   .venv/bin/python -m studio describe replica.step
   .venv/bin/python -m studio describe          # every op
   ```
   Use only the ops your role file lists under "How you act".
3. **Write the script.** Copy the closest file from `studio/examples/` into your task's `output_dir` and edit its
   `INPUTS` dict. The script defines `def main(api):` and returns a JSON-serializable value. Call ops with keyword
   arguments only. `print()` goes to `logs`. Catch `StudioError` around a call when the script can go on without it.
   ```python
   INPUTS = {"image": "sources/photo.jpg", "session": "t-014"}

   def main(api):
       api.replica.new(image=INPUTS["image"], session=INPUTS["session"])
       return api.replica.step(session=INPUTS["session"], op="exposure", value=0.3,
                               agent="asset-editor", reason="subject underexposed")
   ```
4. **Run it.**
   ```
   .venv/bin/python -m studio run work/T-014/edit.py      # or: ... run - < script.py
   ```
   The run prints one JSON object and exits 0 (completed), 3 (paused) or 1 (error).
5. **Read the result status.**
   - `completed`: use `result`. `calls` lists every op with `ok` and `ms`.
   - `paused`: the script called an approval-required op, and that op has NOT run. Do not rerun. Hand `pending`
     (`pending.op` and `pending.args`) to the owner; the owner runs the op.
   - `error`: read `error`, `logs` and `calls`. Ops in `calls` with `ok: true` already ran and changed state:
     remove every one of them from the script (do not recreate the session or rewrite the task), fix the failing
     part, and rerun once. If the rerun also errors, stop and report to the Studio Lead with the error text, the
     `logs`, the script path and the failing op.
6. **Record edits for the replica viewer.** Every image edit is one `api.replica.step` with `agent` set to your
   role name and a one-line `reason` that names what you saw and why the edit fixes it. Lightroom edits enter with
   `api.replica.import_xmp`. The viewer is `runs/replica/<session>/index.html`; `api.replica.render` rebuilds it.
7. **Hand work to the next role through `tasks.*`.**
   - `api.tasks.write(task={...})` puts a schema-checked task in `tasks/inbox/`. Required fields: `id`
     (`T-001`, rework `T-001-r2`), `role`, `pkg`, `round` (1 to 3), `inputs`, `output_dir`, `adobe_touched`.
   - `api.tasks.claim(name="T-001.json")` takes one; `task` is null when another worker won. Move on to the next.
   - `api.tasks.finish(name="T-001.json", result={...})` moves it to `tasks/done/` with your result.
8. **Send work to critique.** First `api.tasks.finish` the task with your result, then run `api.critique.run(task_id="T-001", profile="fixtures/profile_digital.json",
   image=..., text=...)`. The host loads the task by id from `tasks/done/` (else `tasks/claimed/`), so fields such as
   `adobe_touched` come from the stored task, not from your script; an unknown id is an op error. `critique.run` is
   the only way to route a task and the only path to the stage 2 judge; there is no op that routes a verdict you
   supply and no `judge.stage2` op. See "Critique flow" below for where the task lands.

## Critique flow

`critique.run` runs stage 1 (`critic.py`, local code, no model), then stage 2 (`judge.py`, Claude primary;
Codex backup only with `STAGE2_CODEX_BACKUP=1`), then routes the task. It returns the routed task file:

| Case | Lands in |
|---|---|
| Stage 1 and stage 2 pass | `tasks/passed/` |
| Fail at round 1 or 2 | New rework task `<id>-r<round+1>` in `tasks/inbox/` with the reasons, for the same role |
| Fail at round 3 | `tasks/human/` |
| `adobe_touched: true` | `tasks/human/` with stage 1 hints; stage 2 is never called |
| Stage 2 unavailable or image type refused | `tasks/human/` with the cause |

The format comes from `task.inputs.format` (default `post`). Use `critic.stage1` alone for a quick local check of
copy or an image before you hand it on.

## Limits

| Limit | Value |
|---|---|
| Studio run wall clock | 60 s per run |
| Op calls | 200 per run |
| RPC message size | 1 MB |
| Network in scripts | none (bwrap `--unshare-all`); the host runs every op |
| Render outputs (`render.post`, `render.reel` `out`) | under `runs/`; `render.reel` also writes its record to `runs/reels/<reel_sha256>.json` |
| Imports in scripts | stdlib only; project code is reachable only through `api` |
| Claude Code Code Mode script | 10 minutes, unless run in the background (up to two hours) |

Split work that needs more than one run's limits into several runs, one per task.

## Audit log

Every studio run appends one JSON line to `runs/studio/audit.jsonl`: time, script sha256, status and calls. To retrace
a run, find its line by time or sha256 (`sha256sum script.py`) and read its `calls`.
```
tail -n 5 runs/studio/audit.jsonl | jq '{time, status, calls: [.calls[].op]}'
```
