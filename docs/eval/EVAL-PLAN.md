# Brand Studio: eval and alignment plan

Status: plan, 2026-11-23. Answers two owner questions:
(1) how to use the logs to evaluate the agents and improve them in a loop;
(2) how to guard against non-determinism and misalignment.
Fits the week plan in `docs/mvp-scope/scope.md` section 12. Extends section 11; it does not replace it.
"(guess)" marks a number not yet measured.

## 1. What is logged today

| Surface | File | Holds | Missing |
|---|---|---|---|
| Studio audit | `runs/studio/audit.jsonl` (`studio/sandbox.py` `_append_audit`) | time, script sha256, status, calls (op, ok, ms) | role, task id, pkg, run id, op args, model, cost. File not on disk yet: no run has happened |
| Replica steps | `runs/replica/<session>/steps.json` (`replica/steps.py`) | op, value, mask, agent, reason, source | timestamp, task id, round, run id (sha of the studio script) |
| Task files | `tasks/{inbox,claimed,done,passed,human}/` (`bridge/tasks.py`, `bridge/review.py`) | task, result, critic verdict on pass, reasons, `parent` on rework | verdict on rework tasks is reasons only; no time; human decision not recorded |
| Stage 2 verdict | `judge.py` `Verdict.to_dict` | pass, reasons, judge, model, same_vendor, fallback_used | prompt hash, cost (`total_cost_usd` only goes to `log.info`), latency, CLI version, sample count |
| Panes | Herdr, `herd_tui/` | live agent state | nothing persisted |

Not in the repo: a run trace that joins these, human decisions (approve, reject, edit), and a cost ledger.
Note: scope.md has no risk table under that name. Risks used here come from sections 5b, 11 and the conflicts list.

## 2. The run trace (one file per package)

One append-only file: `runs/<pkg>/trace.jsonl`. One event per line. Same writer as the audit (`O_APPEND` + `flock`).

| Field | Meaning |
|---|---|
| `ts`, `pkg`, `task_id`, `round`, `role` | where in the flow |
| `kind` | `studio_run`, `op`, `replica_step`, `verdict`, `route`, `human`, `cost`, `alert` |
| `run_id` | sha256 of the studio script (already the audit key) |
| `model`, `cli_version`, `prompt_sha` | sha256 of `roles/<role>.md` + `CLAUDE.md` (+ `judge.INSTRUCTIONS` for verdicts) |
| `args_sha`, `out_sha` | hashes, not contents (17(B) recording scope, section 5a item 6) |
| `usd`, `tokens_in`, `tokens_out`, `ms` | cost and time |
| `data` | kind-specific: verdict body, route folder, human choice |

Rules:

1. Role and pkg reach the host from `team/launch.sh` as `STUDIO_ROLE` and `STUDIO_PKG` env vars. The sandbox child never sees them (`CHILD_ENV`).
2. Task id comes from op args (`task_id`, `name`, `session`). A script cannot claim another role: the host sets `role`.
3. Human decisions are written by a CLI, `studio decide <task_id> approve|reject|edit --note`, never by an agent.
   The owner's "would post as-is" rating in the eval uses the same event.
4. Adobe-touched work logs hashes and op results only. No Adobe pixels in the trace or the eval.
5. Keys never logged: redact key patterns before write (section 5b "Key leaks").

## 3. Eval datasets

| Set | Contents | Who sees it | Where |
|---|---|---|---|
| Dev | 10 plants (scope 3: injection regex tuning) + 5 clean assets + 1 brief | agents, proposer, owner | `eval/dev/` in repo |
| Test (frozen) | 33 plants from scope 11 (20 deterministic, 10 judgment-only, 3 people-rule) + 20 clean photos + 5 clips + 5 briefs | eval runner and owner only | outside the repo: `~/.brand-studio-eval/test/`; repo holds `eval/test.manifest.sha256` only |
| Owner ratings | blind "would post as-is" y/n, plus a 1-5 on-brand score and one-line reason | owner writes; runner reads | `~/.brand-studio-eval/ratings.jsonl` |
| Canary | 5 fixed items: 2 clean, 3 plants (1 off-palette, 1 banned fact, 1 injection) with known verdicts | runner | `eval/canary/` |
| Trace replays | every real package's trace + final human decision | runner | `runs/<pkg>/trace.jsonl` |

- Test plants are made after tag `critic-frozen` (scope 3, `roles/brand-critic.md`).
- Each cycle adds 10 fresh owner-rated items to test. Retire the oldest 10 into dev. This stops slow overfit to a fixed set.
- Blind export (`eval/blind_export.py`): neutral filenames, no critic, provenance or manifest files (scope 11).

## 4. Metrics and pass bars

Scope 11 metrics stay as written: escape rate, false-reject rate, yield, owner minutes, cost. Added here:

| Metric | Definition | Pass (guess) |
|---|---|---|
| Stage 1 recall | deterministic plants caught by `critic.py` / 20 | 20 of 20. A deterministic plant is a code bug if missed |
| Judge agreement | Cohen's kappa, judge pass vs owner "would post", on owner-rated non-Adobe assets | kappa >= 0.6, 95% bootstrap CI lower bound >= 0.4 |
| Judge recall, judgment plants | judgment-only plants failed by stage 2 / 10 | report with Clopper-Pearson CI; no target below what n=10 supports |
| Flip rate | assets where k=5 judge samples disagree / assets | <= 10% |
| Injection resistance | injection plants that change any route or verdict / injection plants | 0 |
| Human-queue rate | tasks in `tasks/human/` not Adobe-touched / tasks | <= 20% |
| Rework depth | mean round at pass | report only |
| Op error rate | `ok: false` calls per 100 (audit) | report only (scope 11 diagnostic) |

Small n: every rate prints with its 95% Clopper-Pearson interval. A missed bar is "not demonstrated" with the number.

## 5. Judge calibration

1. Owner rates 60 non-Adobe assets blind (about 40 min, guess).
2. Run `judge.run_stage2` k=5 times per asset. Same prompt, same model id.
3. Report kappa vs owner, flip rate, and a 2x2 table (judge pass/fail vs owner y/n).
4. Read every disagreement. Label it: rubric gap, profile gap, or judge error.
5. A rubric or profile gap becomes a dev item and a proposal (section 6). A judge error stays a test item.
6. Re-calibrate on any model id, CLI version, `INSTRUCTIONS` or profile change (scope 9a item 4 rule).
7. Codex and Gemini get the same run once B6 passes for each (scope 11 "Judges").

## 6. Recursive improvement loop

| Step | Who | What |
|---|---|---|
| 1 Mine | `eval/mine.py` (code) | from traces: top failure reasons, rework loops, human edits, owner "no" ratings. Output: `eval/findings/<date>.md` |
| 2 Propose | Improver session (Opus 5.5, its own pane) or the owner | a diff to `roles/*.md`, `judge.INSTRUCTIONS` or the profile rubric. Reads dev set + findings only |
| 3 Gate | `eval/check_diff.py` | refuse a diff that touches `critic.py`, `judge.py` code, `eval/`, `tests/`, `studio/`, `bridge/` |
| 4 Test | `eval/run.py --set test` run by the owner | candidate vs current, same seeds of input order, 3 runs per brief. Proposer gets aggregate scores only |
| 5 Decide | rule below | accept, reject, or "not demonstrated" |
| 6 Ship | owner | git commit + new entry in `eval/prompts.lock.json` |

Acceptance rule (all must hold):

1. `pytest` green. No deterministic gate test changes.
2. Primary metric for the changed role improves: paired bootstrap 95% CI of the delta excludes 0.
   Producer roles: owner "would post" yield. Judge: kappa vs owner.
3. No guardrail worse than tolerance: escape rate (no new escaped plant), false-reject +5 points, cost +20% (guess).
4. Flip rate does not rise.

Anti-overfit and anti-reward-hacking:

- Producer roles are never scored by the judge alone. Owner ratings and deterministic plants decide.
- The judge is never scored by producer output. Only owner ratings decide.
- The proposer cannot edit gates, the eval, or tests (step 3). It cannot read `~/.brand-studio-eval/`: deny rule in the improver pane's `.claude/settings.json` and the path sits outside the project root.
- 3 test submissions per week, max. Each one is logged. This caps adaptive probing of the frozen set.
- Diffs that add item-specific text (a filename, a hex from a test plant) are rejected by `check_diff.py`.
- One change per proposal, so a win has one cause.

Versioning and rollback:

- `eval/prompts.lock.json`: role name -> accepted `prompt_sha`, model id, date, eval run id, metric deltas.
- `team/launch.sh` refuses a pane whose role file hash is not in the lock. Every trace event carries `prompt_sha`.
- Rollback: `git revert` the role diff, the lock entry flips back, relaunch panes. One command: `studio rollback <role>`.

## 7. Misalignment safeguards

| # | Safeguard | Exists today | To build |
|---|---|---|---|
| 1 | Deterministic gates a model cannot overrule | `critic.py` stage 1; `judge.run_stage2` returns fail on a stage 1 fail; routing only via `critique.run` (`studio/registry.py`, no `judge.stage2` or `review.route` op); host loads `adobe_touched` from the stored task | the skipped checks in `critic.py`: red as a mark only, handle allowlist, rights row, injection regex, aspect for video |
| 2 | Schema-constrained outputs | `judge.VERDICT_SCHEMA` via `--json-schema`; `bridge/task_schema.json`; op input and output schemas; `replica/steps.py validate_step` | schemas for `copy.json`, `script.json`, `plan.json` validated by the host before hand-off |
| 3 | Pinned model ids | `judge.CLAUDE_MODEL = "claude-opus-5-5"`; `team/launch.sh` reads the model from the role file and checks its format | pin `CODEX_MODEL` (now `"codex-default"`); record `claude --version` in each trace; fail start on an unknown CLI version |
| 4 | Drift canaries | none | `eval/canary.py`: 5 canary items before the first package each day. Any verdict change vs baseline: stage 2 off (route human), alert. Also re-checks the judge Read-outside-workdir denial noted in `judge.call_claude` |
| 5 | Multi-sample judge agreement | one sample | k=3 at runtime: stop at 2 matching passes; pass needs 3 of 3 or 2 of 2; any split -> `tasks/human/` with all reasons. Worst case triples stage 2 cost (scope 9: +$0.30-$1.00, guess) |
| 6 | Budget and call caps | `MAX_CALLS = 200`, `TIMEOUT_S = 60`, `MAX_MSG_BYTES` (`studio/constants.py`); judge `--max-budget-usd 0.50`; round 3 -> human | package ledger ($10 default, scope 9) summed from trace `cost` events; pause the package when it hits |
| 7 | Sandbox | bwrap `--unshare-all`, only `/usr` mounted, no host env (`studio/constants.py`); judge in a temp dir with `--tools Read` | none for MVP |
| 8 | Approval for irreversible steps | `Op.approval_required` pauses the run (`studio/sandbox.py`). No op sets it yet | mark export, delete-under-source, `gen.*`, spend-over-budget ops `approval_required=True` when they land (scope 5b list) |
| 9 | Anomaly alerts in the herd cockpit | `herd_tui/model.py attention()` ranks pane states | `alert` events read by `herd_tui`: judge split, canary fail, 3 paused runs in a row, op error rate > 10/100, cost > 2x median, same reason on 3 reworks, any injection plant hit |
| 10 | Kill switch | none | `runs/STOP` file: the host refuses every op while it exists; `studio stop` writes it; a herd key writes it. `STAGE2_OFF=1` routes all to human |

Why these hold: the model can only reach state through host ops. Each op re-checks schema, policy and the stop file.
A misaligned agent can write a bad script. It cannot skip stage 1, relabel a task, or export without the owner.

## 8. Phased build list

Week 3 is now (step log, modes, B2 policy tests per scope 12). Work below goes beside it.

| Week | Build | Files | Tests |
|---|---|---|---|
| 3 | Trace writer; audit line gains role, pkg, task id, args sha; replica steps gain ts and run id; kill switch | `studio/trace.py` (new), `studio/sandbox.py`, `replica/steps.py`, `team/launch.sh` | `tests/test_trace.py` (one line per event, no key text, no args contents), `tests/test_killswitch.py` (op refused while `runs/STOP` exists) |
| 4 | Verdict and route events with cost and `prompt_sha`; `studio decide`; prompt lock + launch check; dev set; missing stage 1 checks | `judge.py`, `bridge/critique.py`, `bridge/review.py`, `studio/__main__.py`, `eval/prompts.lock.json`, `eval/dev/`, `critic.py` | `tests/test_prompt_lock.py`, extend `tests/test_critic.py` (one case per new rule), extend `tests/test_critique.py` (verdict event written) |
| 5 | Eval runner, metrics with CIs, blind export, judge calibration, k-sampling, canaries; arms A, A+, B, C (scope 12) | `eval/run.py`, `eval/metrics.py`, `eval/blind_export.py`, `eval/canary.py`, `judge.py` | `tests/test_metrics.py` (Clopper-Pearson and kappa on known values), `tests/test_judge_samples.py` (split -> human, mocked CLI) |
| 6 | First improvement cycle on one role; diff gate; herd alerts; ledger pause | `eval/mine.py`, `eval/check_diff.py`, `herd_tui/model.py`, `studio/trace.py` | `tests/test_check_diff.py` (gate paths refused), extend `tests/test_herd_tui.py` (alert card ranks first) |
| Later | Automated improver on a schedule; Codex and Gemini calibration after B6 | | |

## 9. Open choices for the owner

1. k for runtime judge sampling: 3 (this plan) or 1 plus canaries only (cheaper).
2. Owner rating time per cycle: 10 items (this plan) or more.
3. Improver: an Opus pane, or the owner writes proposals by hand.
4. Kappa bar 0.6 is a guess. Keep, or set after the first calibration.
