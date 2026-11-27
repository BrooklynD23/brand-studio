# Guardrails plan: block/log modes, profile hash, k=3 judge sampling (package 1)

Date 2026-11-27. Binding: decisions.md Q3, Q4, Q16; novelty-plan #5, #7; EVAL-PLAN 7 rows 1, 5.
Out of scope: Approval Seal (pkg 2), passport, red-team fixtures (pkg 4), Codex backup (stays gated off).

## Goal
1. Every stage 1 rule has a mode: `block` (fails the task) or `log` (kept as a finding, does not fail). The profile sets it per rule.
   People/security rules are block-only: code refuses a profile that sets them to `log`, on every entry point.
2. Every stage 1 and stage 2 verdict records `profile_hash` (sha256 of the canonical profile JSON, covering voice/rubric files).
3. Stage 2 takes up to k=3 samples. Any disagreement goes to `tasks/human/` with all reasons.

## Sampling rule (one reading of Q4 + EVAL-PLAN 7 row 5)
- Draw samples one at a time, at most `SAMPLES_K = 3` attempts. An attempt that raises `Stage2Error` counts as an error, not a vote.
- Stop as soon as there are 2 valid samples (`SAMPLES_AGREE = 2`).
  - Both pass: pass, `agreement: "unanimous"`.
  - Both fail: fail, `"unanimous"`, rework as today.
  - One pass, one fail: `"split"`, goes to human. A third vote cannot undo a disagreement.
- Fewer than 2 valid samples after 3 attempts raises `Stage2Error`, and the task goes to human as today.
- So a pass always means 2 of 2 valid samples agree. A third call happens only after an error.
  Typical cost is 2x today; worst case is 3x (EVAL-PLAN 7 row 5 estimate).

## File ownership (no file is in two slices)
| Builder | May edit | May create |
|---|---|---|
| A: modes + hash | `critic.py`, `fixtures/profile_digital.json`, `tests/test_critic.py` | `fixtures/voice_test.md` (test-only voice file) |
| B: sampling | `judge.py`, `tests/test_judge.py`, `tests/test_settings.py` (2 tests), `tests/test_sandbox.py` (2 tests) | none |
| C: routing | `bridge/critique.py`, `bridge/review.py`, `tests/test_critique.py` | none |
Order: A and B run in parallel; B imports `critic.profile_hash` (signature fixed below). C runs after A and B merge.
Nobody edits `studio/registry.py`: `VERDICT_OUT` (line 41) allows extra keys, and the `critique.run` output stays `{"path"}`.

## Interfaces

### critic.py (builder A; module constants stay in critic.py)
```python
RULES: tuple[str, ...] = ("size", "palette", "tone", "banned_facts", "consent")
MODES: tuple[str, ...] = ("block", "log")
BLOCK_ONLY: frozenset[str] = frozenset({"consent"})  # people; add injection/handle_allowlist/rights when those checks land
REF_KEYS: tuple[str, ...] = ("voice_file", "rubric_file")  # optional profile keys, paths relative to the profile's dir
REF_MAX_BYTES = 262_144

@dataclass(frozen=True)
class Finding:
    rule: str; mode: str; text: str
    def to_dict(self) -> dict: ...  # {"rule","mode","text"}

def rule_modes(profile: dict) -> dict[str, str]:  # full map over RULES; missing rule -> "block"
    # ValueError on: modes not a dict, unknown rule id, mode not in MODES, BLOCK_ONLY rule set to "log"
def profile_hash(profile: dict) -> str:  # "sha256:" + hexdigest of
    # json.dumps(profile, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
def load_profile(path: Path) -> dict:  # existing REQUIRED check + rule_modes(p) + refs:
    # for each REF_KEYS entry: resolve under path.parent, hash the bytes, return a new dict with
    # "_ref_sha256": {key: hex}; refuse a file that already holds "_ref_sha256"
def run_stage1(profile: dict, fmt: str, path: Path | None = None,
               text: str | None = None, asset: dict | None = None) -> dict:  # signature unchanged
```
- `run_stage1` calls `rule_modes(profile)` itself, so a hand-built dict cannot skip the block-only guard.
- Split `run_stage1` into `_raw_findings(...) -> list[tuple[str, str]]` (rule, text) plus the mode mapping, to stay under 50 lines.
- Log-mode findings: `log.info("stage1 log-mode %s: %s", rule, text)`. Never dropped silently.
- `fixtures/profile_digital.json` gets `"modes": {"size":"block","palette":"block","tone":"block","banned_facts":"block","consent":"block"}`.
  All block, so existing tests keep their expected values.

Stage 1 verdict JSON:
```json
{"stage": 1, "pass": false, "reasons": ["<block-mode texts only>"],
 "findings": [{"rule": "tone", "mode": "log", "text": "brightness 12.0 outside 40-220"},
              {"rule": "size", "mode": "block", "text": "size 10x10, want 1080x1350 for post"}],
 "profile_hash": "sha256:<64 hex>"}
```
`pass` is true when no block-mode finding exists. `reasons` keeps today's meaning, so `_check_critic` and rework stay unchanged.

### judge.py (builder B)
```python
SAMPLES_K = 3
SAMPLES_AGREE = 2
def _sample(prompt: str, work: Path, image: Path | None) -> tuple[list[dict], list[str]]:  # (valid sample dicts, errors)
def _aggregate(samples: list[dict], errors: list[str], stage1: dict, profile: dict) -> dict:
def run_stage2(task: dict, profile: dict, stage1: dict, image: Path | None = None,
               text: str | None = None) -> dict:  # signature unchanged
```
- `_judge` stays per sample (Codex fallback per sample, still gated). The same prompt goes to every sample; no sample's reasons ever reach another prompt.
- Errors are stored after `re.sub(studio.constants.SECRET_VALUE, REDACTED, e)`.
- `Stage2Error` message: `f"{errors[0]} ({len(errors)} of {SAMPLES_K} samples failed)"`. This keeps the `test_stage2_error_goes_to_human_with_cause` prefix.
- A split logs `log.warning("stage2 split task=%s", id)`, a hook for the herd alert in EVAL-PLAN 7 row 9.

Stage 2 verdict JSON, the exact shape package 2 stores:
```json
{"stage": 2, "pass": true, "reasons": ["<ordered, de-duplicated union of sample reasons>"],
 "agreement": "unanimous", "k": 3,
 "samples": [{"pass": true, "reasons": ["on palette"], "judge": "claude", "model": "claude-opus-5-5",
              "same_vendor": true, "fallback_used": false, "cost_usd": 0.14}],
 "sample_errors": ["<redacted Stage2Error text>"],
 "judge": "claude", "model": "claude-opus-5-5", "same_vendor": true, "fallback_used": false,
 "cost_usd": 0.28, "profile_hash": "sha256:<64 hex>", "stage1": {"<stage 1 verdict above>": "..."}}
```
- `agreement` is one of `"unanimous"`, `"split"`, `"stage1_fail"`. On a split, `pass` is false.
- Top-level `judge` and `model` come from the first valid sample. `same_vendor` and `fallback_used` are true if any sample has them true.
- `cost_usd` is the sum of sample costs, omitted when no sample reported one (today's rule).
- Stage 1 fail path: today's dict plus `agreement: "stage1_fail"`, `k`, `samples: []`, `sample_errors: []`, `profile_hash`, `stage1`.

### bridge/review.py and bridge/critique.py (builder C)
```python
def route_human(root: Path, task: dict, reason: str, critic: dict | None = None) -> Path:
    # writes {"status": "human_queue", "reasons": [reason, *critic["reasons"]], "critic": critic}; critic None = today's shape
```
- `route_review`, Adobe branch: `"hints": [f["text"] for f in critic.get("findings", [])] or critic["reasons"]`, plus `"critic": critic`.
  Stage 1 is local code, so storing it leaks nothing to a vendor.
- `critique_task`:
  - `agreement == "split"`: `route_human(root, task, "judge samples disagree (k=3)", critic=verdict)`.
  - `Stage2Error` and image-type paths: pass `critic=stage1`, so every routed task carries a `profile_hash`.
  - `studio/takeover.py:74` stays as it is (critic None).

## Test fakes (reuse, do not mock the unit under test)
- `tests/test_judge.py` FAKE: if `FAKE_CLAUDE_SEQ` (a JSON list of stdout strings) is set, print item `n`, where `n` is the number of
  "claude" lines already in `FAKE_LOG`, capped at the last item. Otherwise use `FAKE_CLAUDE_STDOUT` as now.
- `tests/test_critique.py` FAKE: same rule, with `n` counted from the lines in `FAKE_MARKER` before appending.

## Named tests
| Test | Proves |
|---|---|
| tests/test_critic.py::test_log_mode_rule_attaches_finding_without_failing | tone=log on a dark image: pass true, reasons empty, finding mode "log" |
| tests/test_critic.py::test_missing_mode_defaults_to_block | a profile with no "modes" still fails a dark image |
| tests/test_critic.py::test_consent_cannot_be_set_to_log | parametrized over load_profile and run_stage1: both raise "block-only" |
| tests/test_critic.py::test_unknown_rule_or_mode_refused | `"tonne": "log"` and `"tone": "warn"` both raise ValueError |
| tests/test_critic.py::test_profile_hash_tracks_profile_and_voice_file | same hash across key order; changes on 1 value edit and on 1 byte of the voice file |
| tests/test_critic.py::test_ref_file_outside_profile_dir_refused | `"../x.md"` and a symlink pointing out of the dir both raise |
| tests/test_judge.py::test_two_matching_passes_stop_at_two_samples | calls == 2x claude, unanimous, cost 0.28, 2 samples |
| tests/test_judge.py::test_split_samples_fail_with_agreement_split | pass then fail: pass false, split, both reasons, 2 calls |
| tests/test_judge.py::test_bad_sample_draws_third | bad, pass, pass: pass true, 1 sample_error, 3 calls |
| tests/test_judge.py::test_fewer_than_two_valid_samples_raises | bad, bad, pass: Stage2Error, 3 calls |
| tests/test_judge.py::test_verdict_records_profile_hash_and_stage1 | `v["profile_hash"] == critic.profile_hash(PROFILE)` and `v["stage1"]` is the input |
| tests/test_critique.py::test_split_samples_go_to_human_with_both_reasons | routed to tasks/human, critic.agreement split, both reasons |
| tests/test_critique.py::test_log_finding_rides_on_passed_task | banned_facts=log: judge runs, passed task holds the log finding |
| tests/test_critique.py::test_adobe_log_findings_become_hints_not_judge_input | Adobe task: hints include the log finding, profile_hash stored, judge never called |
| tests/test_critique.py::test_stage2_error_human_task_carries_profile_hash | a human task from Stage2Error has critic.profile_hash |

Intended updates to existing tests (behaviour changes from 1 sample to 2 or 3; say so in the commit):
| Test | Old | New |
|---|---|---|
| tests/test_judge.py::test_claude_verdict_parsed_same_vendor | exact 1-sample dict, calls ["claude"] | new shape, 2 calls, cost 0.28 |
| tests/test_judge.py::test_bad_claude_output_gate_off_raises | calls ["claude"] | ["claude"] x3 |
| tests/test_judge.py::test_claude_failure_gate_on_uses_codex | calls ["claude","codex"] | ["claude","codex"] x2 |
| tests/test_settings.py::test_judge_uses_settings_model_and_timeout | `(cmd,) = bins()`, timeouts [42] | 2 cmds, both checked; timeouts [42, 42] |
| tests/test_settings.py::test_codex_backup_off_by_default | ["claude"] | ["claude"] x3 |
| tests/test_sandbox.py::test_approved_critique_cost_reaches_ledger and ::test_failed_stage2_cost_reaches_ledger | spent 0.1 | 0.2 (use pytest.approx) |
These must stay unchanged and pass: the Adobe tests in test_judge and test_critique, test_injection_in_text_reaches_prompt_only_as_json, test_judge_workdir_holds_only_the_render.
Proof: each builder runs its own test files. C runs `.venv/bin/python -m pytest tests -q` once after merge.

## Hooks for other packages
1. Pkg 2 Seal: read `task["critic"]` from `tasks/{passed,human,inbox}/<id>.json` (shape above). Recheck the hash with `critic.profile_hash(critic.load_profile(p))`.
2. Pkg 2: Adobe human tasks now carry `critic` (the stage 1 verdict) with `profile_hash`. `hints` stays a list of strings.
3. Pkg 4 red-team: once an injection regex check lands, add its rule id to `RULES` and `BLOCK_ONLY`.
4. EVAL-PLAN 5 calibration (k=5 raw samples, not built): read `verdict["samples"]`, or add a `k` kwarg then. Nothing built now.
5. Herd alerts (EVAL-PLAN 7 row 9): grep for the `stage2 split` warning, or read `agreement == "split"` in tasks/human.

## Security notes
1. **STUDIO_ROLE bypass.** `critique.run` takes the profile path from the agent's script, so a pane can point it at a profile it wrote, with every rule on log.
   Block-only is enforced inside `rule_modes` for every caller, owner or role, so consent cannot be weakened.
   Weakened configurable rules show up as a different `profile_hash` on the verdict and seal. Pinning approved hashes is open question 3.
2. **Key exposure.** No new env reads. Sampling runs on the host in the judge's temp dir. The sandbox child only gets `{"path"}`.
   `sample_errors` hold CLI stderr tails and are persisted to task files, so they go through the `SECRET_VALUE` redaction.
3. **Path escapes.** Ref files resolve under the profile's directory (`resolve()` then `is_relative_to`, which also covers symlinks), must be files of at most REF_MAX_BYTES, and are hashed as bytes.
   The profile path itself is already guarded by `studio/registry.py:65 _p`.
4. **Injection into judge prompts.** Ref file contents are hashed, never sent to the judge. Findings and log hints never enter the prompt.
   Samples are independent (no reasons carried between them). The `modes` values are allowlisted. The profile still goes in the escaped `<data>` JSON block.
5. **Adobe-touched leaks.** The sampling loop runs after `_validate`, which refuses Adobe before any call. Adobe log findings go to human hints only.
   The hash covers profile bytes, never asset bytes. Conflict 5 tests stay unchanged.

## Open questions for the owner (defaults above apply until answered)
1. k=3 reading: is "2 valid samples that agree; a third only after an error" right? The alternative is always 3 and unanimous, about +50% judge cost.
2. Should `banned_facts` (false claims) be block-only like consent? Default: configurable, set to block in the DIGITAL fixture.
3. Should `critique.run` refuse profiles whose hash the owner has not approved? This needs `studio/registry.py` and settings. Proposed for pkg 2.
