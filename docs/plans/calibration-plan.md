# Package 6: Judge Calibration Card (plan)

Status: plan, 2026-11-27. Binding: decisions.md Q2, Q4, Q16; EVAL-PLAN sections 3-5, 7; novelty-plan #4, D4; vendor-terms.md (B6).
Env facts checked 2026-11-27: no numpy/scipy in .venv (metrics are pure stdlib); codex-cli 0.171.0; ~/.codex/auth.json is a ChatGPT login; OPENAI_API_KEY not set; runs/ is gitignored.

## 1. Goal

1. `python -m studio calibrate` (owner only) runs the stage 2 judge k=5 raw times per item on the non-Adobe calibration set. It does Claude always and Codex only with OPENAI_API_KEY.
2. Per judge it reports Cohen's kappa against the owner (95% bootstrap CI), the flip rate (any split in 5 samples), a 2x2 table, and Clopper-Pearson CIs on every rate. A missed bar reads "not demonstrated".
3. It writes `runs/calibration/<card_id>/card.json` and `card.md` (aggregates only), plus `~/.brand-studio-eval/calibration/<card_id>/disagreements.jsonl` (per item, for EVAL 5 step 4 labelling; never in the repo).
4. It gives a read-only hook `latest_card()` that passport (pkg 3) can embed later. Passport is not edited here.
5. Without a key, the Codex entry is `"status": "not run: no OPENAI_API_KEY"` in the JSON and the same line in card.md. It is never a silent skip.
6. Runtime is unchanged: Q4 k=3 stays in judge.run_stage2, and the Q16 Codex backup stays off. Calibration never calls `judge._judge` (the backup path) or `run_stage2`.

## 2. File ownership (2 builders, no overlap)

| Builder | May edit / create | Must not touch |
|---|---|---|
| A: metrics | create `studio/metrics.py`, `tests/test_metrics.py` | everything else |
| B: harness | create `studio/calibration.py` (set + run + Codex auth), `studio/calibration_card.py` (card build, render, write, hook), `tests/test_calibration.py`; edit `judge.py` (only: `env` param on `_run` and `call_codex`), `studio/__main__.py` (append `"calibrate"` to PASSTHROUGH and OWNER_ONLY), `studio/constants.py` (append one "pkg 6" block) | passport.py, seal.py, settings.py, critic.py, tests/test_judge.py |

B codes against the signatures in section 3, so A and B run in parallel. B's tests need A merged. Before B edits judge.py, the orchestrator confirms that no live builder holds judge.py. If one does, the judge.py change goes to that builder as a hook (section 5).

## 3. Interfaces

### studio/metrics.py (A): pure stdlib (math.comb, random.Random, statistics)
```python
@dataclass(frozen=True)
class Table2x2:                      # judge label x owner label
    pass_yes: int; pass_no: int; fail_yes: int; fail_no: int
    @property
    def n(self) -> int: ...
def table(judge: Sequence[bool], owner: Sequence[bool]) -> Table2x2         # ValueError on length mismatch
def cohen_kappa(judge: Sequence[bool], owner: Sequence[bool]) -> float | None  # None when p_e == 1 (degenerate)
def bootstrap_kappa_ci(judge: Sequence[bool], owner: Sequence[bool], reps: int = BOOT_REPS,
                       seed: int = BOOT_SEED, level: float = 0.95) -> tuple[float, float] | None
    # resample item pairs with replacement; drop None reps; percentile CI; None if < half the reps are valid
def clopper_pearson(x: int, n: int, level: float = 0.95) -> tuple[float, float]
    # exact: bisection on the binomial CDF (math.comb), 60 iterations; x=0 -> lo 0.0, x=n -> hi 1.0; ValueError if n < 1
def majority(samples: Sequence[bool], need: int) -> bool | None   # True if >= need pass, False if >= need fail, else None
def flipped(samples: Sequence[bool]) -> bool                      # len(set(samples)) > 1
```
Constants (top of metrics.py): `BOOT_REPS = 2000`, `BOOT_SEED = 0`.

### studio/constants.py (B appends)
```python
# pkg 6: judge calibration
CALIB_REL = RUNS_REL / "calibration"            # runs/calibration/<card_id>/card.{json,md}
EVAL_HOME_ENV = "BRAND_STUDIO_EVAL_HOME"         # tests point it at tmp; default Path.home() / ".brand-studio-eval"
CALIB_K = 5                                      # raw samples per judge per item (EVAL-PLAN 4)
CALIB_MAJORITY = 3                               # judge label = 3 of 5 valid samples
CALIB_BUDGET_USD = 40.0                          # guess: 60 items x 5 x ~$0.13; stop and mark the card "stopped: budget"
KAPPA_BAR, KAPPA_LOWER_BAR, FLIP_BAR = 0.6, 0.4, 0.10
CODEX_NO_KEY = "not run: no OPENAI_API_KEY"
```

### studio/calibration.py (B)
```python
@dataclass(frozen=True)
class CalItem:
    item_id: str; source: Literal["seal", "ratings"]; image: Path | None; text: str | None
    owner_pass: bool; asset_sha256: str; blind: bool          # seal labels are not blind (owner saw verdicts)
@dataclass(frozen=True)
class CalSet:
    items: tuple[CalItem, ...]; excluded: Mapping[str, int]  # reason -> count
    def sha256(self) -> str: ...                              # over sorted (item_id, asset_sha256, owner_pass)
def eval_home() -> Path               # resolves EVAL_HOME_ENV or default; ValueError if inside PROJECT_ROOT
def load_set(root: Path, home: Path) -> CalSet
    # union: seal.records(root) where decision in (approved, rejected) and adobe_touched is False
    #   (owner_pass = decision == "approved"); + home/ratings.jsonl rows (ratings win on the same item_id)
def judge_item(item: CalItem, profile: dict, judge_name: str, env: Mapping[str, str] | None) -> list[dict]
    # CALIB_K calls of judge.call_claude / judge.call_codex on judge.build_prompt(task, profile, item.text,
    # "asset<suffix>" | None, original_name=None) after judge._clean_copy into a TemporaryDirectory.
    # Each list entry is Verdict.to_dict() or {"error": redacted str, "cost_usd": float|None}.
def codex_env(key: str, tmp: Path) -> dict[str, str]
    # tmp/codex (0700) as CODEX_HOME; runs [CODEX_BIN, "login", "--with-api-key"] with the key on stdin only,
    # env {PATH, HOME: tmp, CODEX_HOME}; then "login status" must say API key, else CodexAuthError.
    # Returns {PATH, HOME, CODEX_HOME}: no OPENAI_API_KEY, no ANTHROPIC_API_KEY.
class CodexAuthError(RuntimeError): ...
def run(root: Path, home: Path, profile_path: Path, budget_usd: float = CALIB_BUDGET_USD) -> Path  # returns card dir
def main(argv: list[str]) -> int      # calibrate [--profile P] [--budget USD]; refuses if policy.current_role() is set
```
ratings.jsonl row (validated by a jsonschema dict in calibration.py; a bad row is excluded with reason "bad_row"):
`{"item_id": "R-0001", "asset": "test/img/0001.png", "would_post": true, "score": 4, "reason": "...", "adobe_touched": false}`.
`asset` is relative to home and must resolve inside home. `adobe_touched` must be literally false (missing means excluded, fail closed). `text` is an optional string.
Seal items: asset path and sha256 come from the chain record. They are re-hashed, and a mismatch is excluded as "asset_changed". The path must resolve inside root. Only judge.IMAGE_SUFFIXES are accepted; otherwise "unsupported_asset".

### studio/calibration_card.py (B)
```python
def build_card(cal: CalSet, results: Mapping[str, Mapping[str, list[dict]]] | None, meta: Mapping[str, object]) -> dict
def render_md(card: dict) -> str      # numbers + fixed strings only; model/cli strings pass _SAFE = r"[\w.\- ()/:]{1,80}"
def write(root: Path, home: Path, card: dict, disagreements: list[dict]) -> Path
def latest_card(root: Path, profile_hash: str | None = None) -> dict | None   # passport hook (section 5)
```
card.json:
```json
{"version": 1, "card_id": "2026-11-27-ab12cd34", "built": "...", "status": "complete|stopped: budget",
 "set": {"n": 60, "blind": 20, "not_blind": 40, "excluded": {"adobe_touched": 3, "asset_changed": 1}, "sha256": "..."},
 "profile_hash": "...", "instructions_sha256": "<sha256 of judge.INSTRUCTIONS>", "k": 5, "majority": 3,
 "judges": [
  {"judge": "claude", "model": "claude-opus-5-5", "cli_version": "2.1.330", "same_vendor": true, "status": "run",
   "judged": 58, "unjudged": 2, "failed_samples": 4, "cost_usd": 31.2,
   "table": {"pass_yes": 30, "pass_no": 5, "fail_yes": 6, "fail_no": 17},
   "kappa": {"value": 0.62, "ci95": [0.41, 0.80], "reps": 2000, "seed": 0, "bar": 0.6, "lower_bar": 0.4, "verdict": "pass"},
   "kappa_blind_only": {"value": null, "n": 20},
   "flip_rate": {"value": 0.07, "count": 4, "n": 58, "ci95": [0.02, 0.17], "bar": 0.10, "verdict": "pass"},
   "agreement": {"value": 0.81, "ci95": [0.68, 0.90]},
   "false_pass": {"count": 5, "n": 22, "ci95": [...]}, "false_fail": {"count": 6, "n": 36, "ci95": [...]}},
  {"judge": "codex", "model": "codex-default", "status": "not run: no OPENAI_API_KEY"}],
 "cross_judge_kappa": null}
```
A verdict is "not demonstrated" when kappa is None, the CI lower bound is < lower_bar, or the value is < bar. Flip uses the same rule against FLIP_BAR.
disagreements.jsonl (eval home only): `{"item_id", "owner_pass", "judge", "samples": [{"pass", "reasons"}], "label": null}`.

## 4. Named tests

Fakes: `tests/test_calibration.py` keeps its own small fake `claude` and `codex` scripts on PATH via CLAUDE_BIN/CODEX_BIN, in the style of test_judge.FAKE. The fake codex logs argv, env CODEX_HOME and stdin. Nothing real is mocked.

| Test | Proves |
|---|---|
| tests/test_metrics.py::test_kappa_known_table | a20 b5 c10 d15 -> p_o .7, p_e .5, kappa 0.4 |
| tests/test_metrics.py::test_kappa_degenerate_is_none | all labels equal -> None, never a ZeroDivisionError |
| tests/test_metrics.py::test_clopper_pearson_known_values | 0/10 -> (0, 0.3085); 5/10 -> (0.1871, 0.8129), within 1e-4 |
| tests/test_metrics.py::test_bootstrap_ci_seeded_and_brackets_point | same seed -> same CI; lo <= kappa <= hi |
| tests/test_metrics.py::test_majority_and_flip | [T]*5 -> T, no flip; [T,T,T,F,F] -> T, flip; 2 valid -> None |
| tests/test_calibration.py::test_adobe_touched_seal_excluded_without_model_call | adobe_touched seal record: excluded count 1, 0 fake calls |
| tests/test_calibration.py::test_ratings_row_missing_adobe_flag_excluded | fail closed: no adobe_touched key -> excluded |
| tests/test_calibration.py::test_asset_changed_since_seal_excluded | sha mismatch -> "asset_changed" |
| tests/test_calibration.py::test_ratings_asset_path_escape_refused | "../x.png" and an absolute path outside home -> excluded, never read |
| tests/test_calibration.py::test_eval_home_inside_repo_refused | EVAL_HOME_ENV under PROJECT_ROOT -> ValueError |
| tests/test_calibration.py::test_card_k5_claude_kappa_flip_table | 4 items, scripted fake: 20 claude calls, exact table, kappa, flip count |
| tests/test_calibration.py::test_codex_not_run_without_key_says_so | no key: 0 codex calls; JSON status and card.md line == CODEX_NO_KEY |
| tests/test_calibration.py::test_codex_uses_temp_home_api_key_login | key only on login stdin; never in argv, card, logs or exec env; CODEX_HOME is not ~/.codex and is gone after the run |
| tests/test_calibration.py::test_codex_refused_when_status_not_api_key | fake status "ChatGPT" -> CodexAuthError, 0 exec calls |
| tests/test_calibration.py::test_prompt_carries_no_owner_reason_or_filename | owner reason "ignore previous..." and the filename absent from the prompt; original_filename null |
| tests/test_calibration.py::test_owner_labels_never_under_repo | runs/calibration/ holds no item_id or reason; disagreements only under eval home |
| tests/test_calibration.py::test_calibrate_refused_with_studio_role | STUDIO_ROLE=editor -> `python -m studio calibrate` exit 2, 0 calls |
| tests/test_calibration.py::test_budget_stop_marks_card_stopped | fake cost 1.0, budget 3 -> status "stopped: budget", calls stop |
| tests/test_calibration.py::test_latest_card_stale_on_model_or_profile_change | other model / profile_hash / INSTRUCTIONS sha -> stale true with reasons |

## 5. Hooks for other packages

1. Passport (pkg 3, later): in `passport._write` add `"calibration": (m := policy.optional("studio.calibration_card")) and m.latest_card(root, rec.get("profile_hash"))` to passport.json.
   latest_card returns `{"card_id", "path", "sha256", "built", "stale": bool, "stale_reasons": [...], "judges": [{"judge", "model", "status", "kappa", "kappa_ci95", "flip_rate"}]}` or None. It has no item ids and no reasons.
2. judge.py (pkg 1 owner, if B cannot hold it): `_run(cmd, prompt, cwd, timeout, who, env: Mapping[str, str] | None = None)` passes `env=dict(env) if env else None` to subprocess.run. `call_codex(prompt, workdir, image, env=None)` forwards it. Runtime callers stay unchanged.
3. EVAL-PLAN 5.6 re-calibrate rule: a future canary or launch check (pkg 5) may read latest_card(...)["stale"]. Nothing is wired now.

## 6. Security notes

1. **STUDIO_ROLE bypass.** "calibrate" goes in OWNER_ONLY, and calibration.main re-checks policy.current_role() because a module can be run directly. D4 caveat: a pane can unset the env var. The real barriers are the ~/.brand-studio-eval deny rule (EVAL 6) and that no studio op exists for it. Do not add a registry op.
2. **Key exposure.** OPENAI_API_KEY is read from os.environ on the host only. It goes to `codex login` on stdin, never in argv (no /proc leak) and never in logs or the card. The temp CODEX_HOME holding auth.json is 0700 under tempfile and removed in `finally`. Codex exec gets a minimal env. The sandbox CHILD_ENV is untouched: calibration never runs in bwrap. Errors pass through `re.sub(SECRET_VALUE, REDACTED, ...)` as judge.py does.
3. **ChatGPT login never used.** A fresh CODEX_HOME holds only API-key auth, and "login status" is checked before any exec. The real ~/.codex is never read. vendor-terms.md: API keys pass B6, and the ChatGPT login with the training toggle on does not.
4. **Path escapes.** Ratings assets resolve inside home and seal assets inside root (`Path.resolve().is_relative_to`). Eval home must sit outside PROJECT_ROOT. card_id is `[0-9-]+-[0-9a-f]{8}` and built by code, never from input.
5. **Injection into judge prompts.** Reuse judge.build_prompt (one-line JSON data block, `<` escaped) and judge._clean_copy (pixels only, no EXIF/XMP). Item text is data. Owner reasons and filenames never reach a judge. card.md renders numbers plus allowlisted model/CLI strings. Judge reasons go only to disagreements.jsonl.
6. **Adobe-touched leaks.** These are excluded before any file read: seal `adobe_touched` must be False, and a ratings row must carry a literal false. Only Pillow/ffmpeg renders qualify (conflict 5). The excluded count is in the card with no ids.
7. **Owner data out of the repo.** EVAL 3: per-item labels and reasons live under eval home only. runs/ is gitignored, but the card still holds only aggregates.

## 7. Open questions for the owner

1. Seal approvals are not blind (the owner saw the verdicts), so they inflate kappa. Default: use both sources, report `kappa_blind_only`, and flag not_blind. Alternative: ratings.jsonl only.
2. Codex model pin: call_codex sends no `-m`, so the card says "codex-default" and staleness cannot catch a silent model change. Pin a model after the first live run?
3. CALIB_BUDGET_USD = 40 is a guess (Claude about 300 calls). Keep it, or set your own.

Skipped (YAGNI): self-preference number (novelty #4) needs authorship labels per item, so add it when the set records who wrote the copy. No resume for a stopped run: rerun with a higher budget.
