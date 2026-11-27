# Week 3 build plan: step log, modes, revert, takeover, local page, runtime settings, team autostart

Date: 2026-11-23. Source: `docs/mvp-scope/scope.md` rev 19 week 3 row, 5a, 5b, 10 (CI 3-6), B2; owner requests (a)-(c).
Conflicts in force: 4 (Claude primary judge, Codex backup gated), 5 (option B: Adobe-touched to human review only), 8 closed as allowed.

## 1. How the app runs today

No long-running companion exists. Every process is started by the owner or by an agent's Bash call.

| Process | Started by | Lives | State it touches |
|---|---|---|---|
| `herdr` server + workspace `w3` | `./herd` (`herd_tui/herdr.py:ensure_server` starts it if down) or the owner | until stopped | panes |
| `./herd` cockpit (`herd_tui`) | owner | until `q` | reads `herdr agent list`; shows roster as cards, MISSING if absent; never starts agents |
| 6 Claude panes (studio-lead, asset-editor, copywriter, script-generator, director, brand) | panes made by hand; `team/launch.sh --apply` restarts idle, unfocused ones with `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --strict-mcp-config --model M --append-system-prompt-file roles/R.md` | interactive | stalls at the Code Mode first-start prompt ("Yes, turn on Code Mode") until a human answers |
| brand-critic pane | by hand; `launch.sh` never restarts it | interactive | - |
| `python -m studio run X.py` | an agent's Bash call | one script, 60 s | host answers op calls from a bwrap child (`studio/sandbox.py`); appends one line per run to `runs/studio/audit.jsonl` (time, sha256, status, calls) |
| `claude -p` judge | `critique.run` -> `bridge/critique.py` -> `judge.py:call_claude` | one call, 180 s | temp dir with a copy of the render; Codex only if `STAGE2_CODEX_BACKUP=1` |
| replica viewer | static `runs/replica/<session>/index.html`, opened by hand | - | `steps.json`, rendered frames |

Settings today: Python constants (`studio/constants.py`, `judge.py:22-27`, `replica/render.py:24`, `herd_tui/config.py`) plus env
(`STAGE2_CODEX_BACKUP`, `CLAUDE_BIN`, `CODEX_BIN`, `HERDR_BIN`, `HERD_WORKSPACE`). A change needs an edit and a restart. Approval: `Op.approval_required` pauses the run; no op is marked, and no command lets the owner run a pending op.

## 2. How it runs after week 3

Still no daemon. Short-lived processes share state through files, each with one writer rule:

| File | Written by | Read by |
|---|---|---|
| `config/studio.json` (settings) | `studio config set`, local page | every process, re-read when its mtime changes |
| `runs/studio/state.json` (Running, Paused, Human control, Aborted) | `studio pause|resume|takeover|handback|abort`, local page | sandbox before every op call |
| `runs/studio/steps.jsonl` (step log, append-only, flock) | sandbox, settings writes, control changes | page, `studio log --follow`, budget ledger |
| `runs/studio/pending/<id>.json` | sandbox on an `ask` decision | page, `studio approve|deny <id>` |
| `runs/studio/code/<sha256>.py` | sandbox, before the child starts | audit |
| `runs/studio/page.json` (port, token; mode 0600) | `studio page` at start | owner's browser link, tests |

Flow: owner runs `./herd` -> server up -> `team/launch.sh --apply --missing` in the background (creates missing roster panes, starts
Claude with Code Mode, answers the first-start prompt, adds a `studio` pane running `python -m studio page`, which prints
`http://127.0.0.1:<port>/#<token>` and tails the step log). Agents keep calling `studio run`; each op call now passes
control state -> policy (mode, role, budget, approval list) -> runs or parks in `pending/` -> one step line.

## 3. Scope items that no longer fit, and the minimal version

| Scope text | Why it does not fit | Week 3 version |
|---|---|---|
| Deno sandbox, `execute(code)` TypeScript, `runs/<pkg>/<task>/code/NNN.ts` (4, week 2) | replaced by the `studio` bwrap Python harness (owner, 2026-11-23) | `test_sandbox.py` checks bwrap: no net, env, fs; call cap; code saved to `runs/studio/code/<sha>.py` before run |
| `studio-mcp` stdio shim | superseded (2) | none; CLI only |
| Plugin socket, 6-digit pairing, plugin allowlist (5b, B2) | no `plugin/`, Photoshop not wired | the socket is the local page server: 127.0.0.1 only, free port in `page.json`, token, Origin check, rate limit, action allowlist. Pairing code waits for the plugin (week 4+) |
| "Take control" in the plugin panel, history-state check (5a 4-5) | no plugin | takeover is a control state that locks all ops; `handback` writes a `human_edit` step with the sha256 of the asset file the owner changed and flags it for human review |
| `project.json` as the replay log (5, 3) | not built (week 4) | replica `steps.json` is the replay log; `project.json` wraps it later |
| `runs/<pkg>/steps.jsonl` | `studio run` does not know the package | one `runs/studio/steps.jsonl` with a `pkg` field (from the task, else `STUDIO_PKG` env, else null); decision 3 |
| 50 binding calls per execute | code has 200 (`MAX_CALLS`) | a setting, `sandbox.max_calls`, default 200 |
| `studio budget set` (9) | no ledger | `studio config set budget.package_usd 10`; ledger = sum of `cost_usd` in steps for the pkg |
| Codex judge in WSL2 bwrap (5b) | gated off | not built; `test_sandbox` checks the Claude judge temp dir only |
| CI 3 "Deno denies", CI 8-10 | no Deno, no plugin, no eval yet | CI 3-6 only (WP7) |

## 4. Work packages (parallel; no file is owned by two packages)

Contract freeze first: the signatures below are the only coupling. A package that needs another's function before it lands
stubs it in its own test with `monkeypatch`, never in the other's file.

### WP1 Runtime settings (owner request a)
- Goal: one validated settings file, live reload, env overrides, CLI; wire the judge and replica preview to it.
- Owns: `studio/settings.py`, `config/studio.json`, `config/studio.schema.json`, `tests/test_settings.py`, edits to `judge.py` (constants -> settings) and `replica/render.py` (`PREVIEW_MAX` -> setting).
- Provides:
  - `get(key: str) -> Any` (dotted key; env `STUDIO_<KEY>` with `.` -> `__`, upper case, wins; `STAGE2_CODEX_BACKUP=1` stays an alias for `judge.codex_backup`)
  - `snapshot() -> dict` (merged, validated view), `set_value(key: str, value: Any, actor: str) -> dict` (validate whole file, atomic write, then `steplog.append({"kind": "setting", ...})`)
  - `main(argv: list[str]) -> int` for `studio config show|get KEY|set KEY VALUE`
- Reload: `get` stats the file; on mtime change it re-reads and validates; an invalid file keeps the last good values and logs the error (never half-applies).
- Keys (bounds in the schema): `mode` (default|auto), `judge.model` (enum of Claude ids), `judge.timeout_s` (10-600), `judge.budget_usd` (0.05-2), `judge.codex_backup` (bool, false), `budget.package_usd` (0-50, 10), `sandbox.timeout_s` (5-300, 60), `sandbox.max_calls` (1-500, 200), `roles.<role>.model` (enum), `replica.preview_max` (256-4096, 1600), `herd.poll_s`, `team.autostart` (bool, true).
- Live vs restart: everything is read per call except `roles.*.model` (next pane start) and `herd.poll_s` (next `./herd` start); `show` marks which.
- Tests: `test_defaults_validate`, `test_bad_value_rejected_keeps_last_good`, `test_env_override_wins`, `test_reload_on_mtime_change`, `test_set_is_atomic_and_logged_with_actor`, `test_model_enum_has_no_grok_or_antigravity`, `test_judge_uses_settings_model_and_timeout`, `test_codex_backup_off_by_default`.
- Closes: owner request a; 9 "budget set"; conflict 4 gate kept (default off).

### WP2 Step log and recording scope (5a 3, 5a 6; request c)
- Goal: one step per op call, written by the sandbox; code saved before it runs; only our own protocol fields recorded.
- Owns: `studio/steplog.py`, `studio/sandbox.py`, `studio/constants.py`, `tests/test_sandbox.py`, `tests/test_steplog.py`.
- Provides: `append(entry: dict) -> dict` (adds `seq`, `time`; drops nothing silently: an unknown key raises), `tail(n: int = 50, pkg: str | None = None) -> list[dict]`, `spent_usd(pkg: str) -> float`, `main(argv) -> int` for `studio log [--follow] [--pkg P]`.
- Step line (JSON, keys allowlisted): `seq, time, kind (op|setting|control|human_edit|revert), run_sha, role, pkg, op, args (validated args; strings over 200 chars cut, keys never logged), target (session, task_id or path), effect (op summary), model, cost_usd, decision (allow|ask|deny), status (ok|error|paused|refused), ms, out_sha256, error`.
- Sandbox change: `_Run.handle` calls `control.gate(op.name)` then `policy.decide(...)`; `allow` runs, `ask` writes `pending/` and ends the run `paused` (same contract as today), `deny` returns an op error. Limits read from WP1 `get`. The audit line stays.
- Depends on: WP1 `get`; WP3 `gate`, `decide`, `Decision`.
- Tests: `test_code_saved_before_child_starts`, `test_one_step_per_op_call`, `test_step_keys_are_allowlisted` (17(B): no UI content, no raw payloads), `test_long_strings_cut_and_keys_redacted`, `test_concurrent_runs_never_interleave`, `test_no_net_env_fs_in_child`, `test_call_cap_from_settings`, `test_judge_workdir_holds_only_the_render`.
- Closes: 5a 3, 5a 6, CI 3, part of B2 (sandbox).

### WP3 Modes, policy, control state, approvals, budget (5a table, 5a 2, 5b list)
- Goal: Default and Auto decide per op; Pause, Take control, Abort hold the team; the owner approves parked ops.
- Owns: `studio/policy.py`, `studio/control.py`, `studio/__main__.py` (wires every subcommand below), `tests/test_policy.py`, `tests/test_modes.py`.
- Provides:
  - `OP_KINDS: dict[str, str]` (`edit`, `read`, `vendor_send`, `generate`, `export`, `delete`); `critique.run` = `vendor_send` (decision 1); an op missing from the table is `deny`.
  - `@dataclass(frozen=True) class Decision: action: str; reason: str`
  - `decide(op_name: str, args: dict, *, mode: str, role: str | None, pkg: str | None) -> Decision`: approval list (spend over budget, delete under sources/, export, enable generation) is `ask` in both modes; Default asks for every non-`edit`/`read` kind; Auto allows the rest. `gen.*` only for role `brand` and still `deny` until the B1 gate.
  - `gate(op_name: str) -> str | None` (refusal text in Paused, Human control, Aborted; None when Running)
  - `set_state(state: str, actor: str, note: str = "") -> dict`, `state() -> dict`, `pending() -> list[dict]`, `approve(pid: str, actor: str) -> dict` (runs the parked op once, host side, logs it), `deny(pid: str, actor: str) -> dict`
  - CLI: `studio mode default|auto`, `pause|resume|takeover|abort`, `handback --file PATH --note T` (calls WP4), `approve|deny ID`, `pending`, `config ...` (WP1), `log ...` (WP2), `page` (WP5), `revert ...` (WP4)
- Role: from `STUDIO_ROLE`, set per pane by `launch.sh` (decision 4).
- Tests: `test_unknown_op_is_denied`, `test_no_publish_share_upload_op_exists`, `test_gen_ops_denied_without_both_gates`, `test_budget_over_limit_asks_in_both_modes`, `test_adobe_touched_never_reaches_stage2_model_or_vendor`; `test_default_runs_edit_ops`, `test_default_asks_for_vendor_send`, `test_auto_stops_at_approval_list`, `test_paused_refuses_new_calls`, `test_takeover_locks_all_ops`, `test_aborted_exports_nothing`, `test_approve_runs_pending_once`.
- Closes: 5a table, 5a 2, 5a 5 (round 3 and approval auto-pause), 5b approval list, CI 5, CI 6 (with WP4).

### WP4 Revert by replay and hand back (5a 1, 5a 4; request c)
- Goal: revert a replica session to step N by re-rendering the first N steps; record owner hand edits.
- Owns: `replica/__main__.py` (`revert` subcommand), `replica/steps.py` (`source: "human"` allowed), `studio/registry.py` (`replica.revert` op), `studio/takeover.py`, `tests/test_revert.py`.
- Provides: `python -m replica revert SESSION --to N [--confirm]`; op `replica.revert(session: str, to_step: int, confirm: bool = False) -> {"index": str}`; dropped steps move to `reverted.json` (never deleted); a dropped `human_edit` step needs `confirm` else the op errors with the warning; `takeover.handback(root: Path, path: str, note: str, actor: str) -> dict` writes a `human_edit` step with the file's sha256 and sets the task's human-review flag.
- Depends on: WP2 `append` (step lines `revert`, `human_edit`).
- Tests: `test_revert_to_n_equals_fresh_replay` (frame sha256 equal to a session built from the first N steps), `test_revert_keeps_dropped_steps`, `test_revert_past_human_edit_needs_confirm`, `test_handback_records_hash_and_flags_review`, `test_revert_op_is_edit_kind` (runs in Default).
- Closes: 5a 1, 5a 4 (minimal), CI 6 "revert replays N ops".

### WP5 Local page: log, mode, 4 buttons, approvals, settings UI (5a 7, B2 socket; request a UI)
- Goal: one stdlib `http.server` page on 127.0.0.1, token-gated, that shows and changes everything the CLI does.
- Owns: `studio/page.py`, `studio/page.html`, `tests/test_socket.py`.
- Provides: `serve(root: Path, port: int = 0) -> None` (writes `page.json` 0600 with port and token, `secrets.token_urlsafe(32)`); `main(argv) -> int`.
  - Routes, all need header `X-Studio-Token` and an `Origin` equal to `http://127.0.0.1:<port>`: `GET /api/state` (state, mode, settings snapshot, pending, last 50 steps), `POST /api/control` {state}, `POST /api/mode` {mode}, `POST /api/settings` {key, value}, `POST /api/approve` {id}, `POST /api/deny` {id}. Anything else 404; bodies over 16 KB 413; 20 requests/s then 429.
  - Page: step log table, mode switch, Pause, Resume, Take control, Abort, pending list with Approve and Deny, settings form generated from `config/studio.schema.json`; CSP like `replica/viewer.html`; links to replica viewers.
- Depends on: WP1 `snapshot`, `set_value`; WP2 `tail`; WP3 `state`, `set_state`, `pending`, `approve`, `deny`.
- Tests: `test_binds_loopback_only`, `test_port_file_written_mode_0600`, `test_no_token_refused`, `test_bad_token_refused`, `test_wrong_origin_refused`, `test_unknown_route_refused`, `test_bad_setting_rejected_with_message`, `test_mode_change_is_logged_with_actor_page`, `test_rate_limit_429`.
- Closes: 5a 7, CI 4, B2 port discovery and token (plugin pairing later).

### WP6 Automatic team start (owner request b)
- Goal: `./herd` brings up every missing roster agent; `launch.sh` answers the Code Mode first-start prompt itself.
- Owns: `team/launch.sh`, `herd_tui/autostart.py`, `herd_tui/__main__.py`, `tests/test_launch.py`, `tests/fixtures/fake_herdr` (stub on PATH that records calls and replays canned output).
- launch.sh: new `--missing` (start only roster names absent from `w3`); a missing role gets `herdr pane split --pane <any w3 pane> --direction right --cwd ROOT --no-focus --env CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 --env STUDIO_ROLE=<role>`, then `herdr agent start <role> --kind claude --pane <id> --timeout 60000 -- --strict-mcp-config --model M --append-system-prompt-file roles/<role>.md`. Model from `python -m studio config get roles.<role>.model`, fallback `roles/<role>.md`. brand-critic: still never restarted, but started when missing. Also ensures the `studio` pane running `python -m studio page`.
- Prompt answer: after start, `herdr pane wait-output <pane> --match "turn on Code Mode" --timeout 15000`; on a match, `herdr pane send-keys <pane> Enter`, then `wait-output` must no longer match and `herdr agent wait <pane> --until idle`; still showing the prompt -> the role is marked FAILED, never retried in a loop. The confirming key is (unverified): record it at the first run with `herdr pane read <pane> --lines 20` and keep it in one variable `CODE_MODE_CONFIRM_KEYS`.
- herd: after `ensure_server`, if `team.autostart` and roster names are missing, `autostart.start_missing(missing: tuple[str, ...]) -> subprocess.Popen` runs `team/launch.sh --apply --missing` in the background, output to `runs/herd-tui/launch.log`; cards show STARTING until the agent appears. One attempt per herd start.
- Tests: `test_dry_run_prints_commands_only`, `test_missing_role_gets_new_pane_and_agent_start`, `test_code_mode_prompt_answered_once`, `test_prompt_still_up_marks_failed`, `test_busy_or_focused_pane_untouched`, `test_model_from_settings_then_role_file`, `test_herd_autostart_only_when_missing_and_enabled`.
- Closes: owner request b; 3 "Herdr panes" partly (week 4 row).

### WP7 CI 3-6
- Goal: GitHub Actions runs scope CI steps 1-6 on every PR; no paid calls.
- Owns: `.github/workflows/ci.yml`, `requirements-dev.txt` (pillow, jsonschema, pytest, ruff; pinned to the `.venv` versions).
- Steps: `apt-get install bubblewrap ffmpeg`; `sysctl kernel.apparmor_restrict_unprivileged_userns=0` (ubuntu-24.04 blocks bwrap user namespaces otherwise; unverified on runners); `ruff check .`; `pytest -q tests`; then `test_sandbox.py`, `test_socket.py`, `test_policy.py`, `test_modes.py test_revert.py` as named steps. `claude` and `codex` are absent on runners: judge tests already stub `CLAUDE_BIN`.
- Tests: the workflow itself; a red run blocks merge.
- Closes: CI 3-6 (week 3 row).

## 5. Order and merge

1. Freeze contracts (this file, section 4). 2. WP1-WP7 in parallel, each in its own worktree. 3. Merge WP1, then WP3, WP2, WP4, WP5, WP6, WP7 (contract order; each merge runs `pytest -q tests`). 4. One review of the whole change set. 5. Owner smoke: `./herd` on a machine with no panes; switch Auto on the page; pause; approve one critique.

## 6. Safeguards for non-deterministic agents (built this week)

- Every action crosses one choke point (sandbox) that checks state, mode, role and budget before it runs, and logs it.
- Settings that widen authority (`mode`, `budget.package_usd`, `judge.codex_backup`) change only through the CLI or the token-gated page and are logged with the actor; add a Claude Code deny rule for `Edit|Write(config/**)` and `Bash(*studio config set*)`, `Bash(*studio mode*)`, `Bash(*studio approve*)` in the team panes (decision 2).
- Schema bounds on every setting; an invalid file never applies; model ids are an enum, so a typo or a banned vendor cannot load.
- Unknown op kinds deny; revert never deletes; the step log is the evidence an eval reads later (role, model, cost, decision, verdict path).

## 7. Open owner decisions (5)

1. Is `critique.run` (sends a non-Adobe render to Claude) a "vendor send" that asks in Default mode? Recommend yes; Auto runs it.
2. Authority settings (mode, budget, Codex backup, approvals) only from the owner's CLI or page, with deny rules so team panes cannot run those commands. Recommend yes.
3. One `runs/studio/steps.jsonl` with a `pkg` field instead of `runs/<pkg>/steps.jsonl`. Recommend yes.
4. Role identity from `STUDIO_ROLE` set at pane start (an agent could change it); per-pane tokens later with the plugin. Recommend yes for week 3.
5. The budget ledger counts judge and routed calls only; pane spend is billed by each Claude Code session and is not visible to the ledger. Accept for the MVP, or cap each pane with `--max-budget-usd` (may work with `-p` only: unverified)? Recommend accept, revisit with the router (week 4).
