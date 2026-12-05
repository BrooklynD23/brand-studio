# Rejection Memory plan: owner rejections become regression cases; rule proposals need the owner (package 5)

Date 2026-11-27. Binding: decisions.md Q6, Q9, Q10; novelty-plan #3 and D3 (option A), section 5 item 2; scope conflict 5.
Reads: seal-plan.md (record shape; line 130 says pkg 5 reads `seal.records(root)`), EVAL-PLAN 5-7 (calibration, improver gate).
Out of scope now: the learner (anything that writes proposals on its own), page/cockpit UI for proposals, video cases.

## Goal
1. `studio memory sync` copies every sealed, non-Adobe **rejection** from the seal chain into a case store outside the repo:
   asset bytes (sha-checked), owner reason, stage 1/2 verdicts, profile_hash. Adobe-touched: nothing stored, not even the reason.
2. A pytest set replays each case against `critic.py` (always) and `judge.py` (owner opt-in, costs money). A case the pipeline
   caught at seal time must still be caught: that is the regression contract. Cases it missed are "open escapes", listed only.
3. A learning flag, off by default. `studio memory learning on` is owner-only and refused before 10 non-Adobe sealed decisions
   (approved + rejected) on an intact chain. Learning itself (who writes proposals) is not built now.
4. A proposal record (one profile change, linked cases) and `studio rules approve|reject P-001`, owner-only. Nothing auto-applies;
   approve applies exactly the one change after re-validating the profile.

## Where cases live: `~/.brand-studio/memory/` (dir 0700, files 0600)
1. The repo is public; cases hold asset copies and owner reasons. `runs/` is gitignored but sits inside the project root,
   which every pane can Read, including the Q6 improver that may see aggregate scores only (EVAL-PLAN 6 anti-overfit).
2. Same precedent as `~/.brand-studio/keys/` (Q14) and `~/.brand-studio-eval/` (EVAL-PLAN 6). Survives `rm -rf runs`.
3. bwrap mounts only `/usr` (constants.BWRAP_ARGS), so no sandboxed script sees it. Resolved at call time from `Path.home()`
   (tests set HOME), like KEYS_DIR_PARTS.
Layout: `cases/<task_id>.json`, `assets/<sha256><suffix>`, `learning.json`, `proposals.jsonl` (append-only, flock).

## File ownership (no file is in two slices)
| Builder | May edit | May create |
|---|---|---|
| A: store + flag | `studio/constants.py` (pkg 5 block at the end; adds "memory" to STEP_KINDS) | `studio/memory.py` (< 300 lines), `tests/test_memory.py`, `tests/test_rejection_cases.py` |
| B: proposals | none | `studio/proposals.py` (< 250 lines), `tests/test_proposals.py` |
Order: A lands constants first (one small commit), then A and B work in parallel against the signatures below.
Nobody in pkg 5 edits seal.py, critic.py, judge.py, bridge/, registry.py, sandbox.py. `studio/__main__.py`: hook 1 (its owner).

## Constants (studio/constants.py, builder A)
```python
# Package 5 rejection memory (rejection-memory-plan.md). Owner data lives under home, never in the repo or sandbox.
MEMORY_DIR_PARTS = (".brand-studio", "memory")  # under Path.home(), resolved at call time
MEMORY_DIR_MODE, MEMORY_FILE_MODE = 0o700, 0o600
LEARNING_MIN_DECISIONS = 10  # non-Adobe sealed decisions before learning may be enabled (orchestrator brief)
MEMORY_DEFAULT_PROFILE = "fixtures/profile_digital.json"  # tasks do not record their profile path
MEMORY_JUDGE_ENV = "STUDIO_MEMORY_JUDGE"  # =1: owner opts the regression set into live judge calls
PROPOSAL_ID_RE = r"^P-[0-9]{3,}$"
PROPOSAL_KEYS = ("palette", "palette_max_distance", "palette_min_share", "brightness_range", "saturation_range",
                 "banned_facts", "modes")  # never REF_KEYS, _ref_sha256, name, wordmark
PROPOSAL_PATH_MAX = 2  # ["modes", "tone"] at most
PROPOSAL_VALUE_MAX = 4000  # bytes of canonical JSON
PROPOSAL_DECISIONS = ("approved", "rejected")
```

## Interfaces
### studio/memory.py (builder A)
```python
class MemoryRefused(ValueError): ...
@dataclass(frozen=True)
class Case:
    task_id: str; seal_sha: str; seal_seq: int; time: str; reason: str; fmt: str
    asset_kind: str              # "file" | "text"
    asset_sha256: str
    asset_file: str | None       # "assets/<sha>.png" relative to memory_dir(); None if missing/changed/escaped
    text: str | None             # copy text, only when its sha matches the seal record
    stage1: dict | None; stage2: dict | None; profile_hash: str | None
    caught_by: str | None        # "stage1" | "stage2" | None (an escape: the pipeline passed it, the owner rejected)
def memory_dir() -> Path                                   # creates with MEMORY_DIR_MODE
def sync(root: Path) -> list[str]                          # new case ids; idempotent; refuses if seal.verify(root) != []
def cases() -> list[Case]                                  # validated on load; bad file -> logged, skipped
def decision_count(root: Path) -> int                      # non-Adobe records in seal.records(root)
def learning_enabled() -> bool                             # False when learning.json is missing or unreadable
def set_learning(root: Path, on: bool) -> dict             # owner-only; "on" refused below LEARNING_MIN_DECISIONS
def replay_stage1(case: Case, profile: dict) -> dict       # critic.run_stage1 on the stored asset/text, no model
def prompt_data(items: list[Case]) -> str                  # the only way a case reaches a model (security 4)
def main(argv: list[str], root: Path) -> int               # memory sync|status|cases|learning on|off|status
```
- sync source of truth is the chain, never a task file alone: `[r for r in seal.records(root) if r["decision"] == "rejected"
  and not r["adobe_touched"]]`, then `tasks/rejected/<id>.json` must exist, hold `seal.sha == r["sha"]` and
  `adobe_touched is False` (both checked; either fails -> skip, log the task id only). fmt via `bridge.critique._format(task)`.
- Asset copy: resolve `r["asset"]["path"]` under root (refuse escape), suffix in `critic.IMG_EXT`, sha256 must equal the seal
  record; else `asset_file=None` with the reason kept. Written tmp + `os.replace`, mode 0600.
- Case JSON = `dataclasses.asdict(Case)` plus `"v": 1`. learning.json: `{"enabled": bool, "time": str, "decisions": int}`.
- replay_stage1 returns `{"task_id", "caught_by", "now_pass": bool, "regressed": bool, "reasons": [...],
  "profile_hash_then", "profile_hash_now"}`; regressed = caught_by == "stage1" and now_pass.
- status prints `{"cases": n, "escapes": n, "missing_assets": n, "decisions": n, "learning": bool, "min": 10}`.

### studio/proposals.py (builder B)
```python
class ProposalRefused(ValueError): ...
@dataclass(frozen=True)
class Change:
    path: tuple[str, ...]; value: object
    @classmethod
    def of(cls, raw: dict) -> Change                       # {"op": "set", "path": [...], "value": ...}; boundary checks
def create(root: Path, profile_rel: str, change: dict, cases: list[str], rationale: str, author: str) -> dict
def pending() -> list[dict]                                # proposals with no decision line yet
def decide(root: Path, pid: str, decision: str, reason: str = "", actor: str = "owner") -> dict
def main(argv: list[str], root: Path) -> int               # rules propose FILE | list | approve P-001 [--reason T]
                                                           #   | reject P-001 --reason T
```
proposals.jsonl lines (append-only; ids sequential; one decision per id, final):
```json
{"kind": "proposal", "id": "P-001", "time": "...", "author": "owner", "profile": "fixtures/profile_digital.json",
 "base_profile_hash": "sha256:...", "change": {"op": "set", "path": ["modes", "tone"], "value": "log"},
 "cases": ["T-012", "T-019"], "rationale": "<= SEAL_REASON_MAX chars, no control chars"}
{"kind": "decision", "id": "P-001", "time": "...", "decision": "approved", "reason": "...", "actor": "owner",
 "profile_hash_before": "sha256:...", "profile_hash_after": "sha256:..."}
```
- create refuses: learning off; profile path not under root or not `.json`; top key not in PROPOSAL_KEYS or not already in
  the profile; path longer than PROPOSAL_PATH_MAX; value over PROPOSAL_VALUE_MAX; a case id not in `memory.cases()`; bad rationale
  (seal's text rule: SEAL_REASON_MAX, no control chars).
- decide(approved): role check, flock, role check again, pending check, current `critic.profile_hash(critic.load_profile(p))`
  == base (else "stale: re-propose"), apply the set to a copy, write a tmp file in the profile's dir, `critic.load_profile(tmp)`
  (keeps BLOCK_ONLY and REQUIRED), `os.replace`, append the decision line, `steplog.append({"kind": "memory", "target": pid,
  "effect": decision, "actor": actor, "note": "", "status": "ok"}, root)`. The owner commits the profile change in git.
- decide(rejected): needs a reason; profile untouched. The owner's own edit of the profile outside this flow stays allowed.

## Named tests
| Test | Proves |
|---|---|
| tests/test_memory.py::test_sync_stores_non_adobe_rejection | case file has reason, verdicts, asset copy with the sealed sha; modes 0700/0600 |
| tests/test_memory.py::test_sync_never_stores_adobe_touched | Adobe rejection: no case, and its reason bytes appear nowhere under memory_dir() |
| tests/test_memory.py::test_sync_ignores_task_file_not_in_chain | a forged tasks/rejected file (sha not in chain) is not stored |
| tests/test_memory.py::test_sync_refuses_broken_chain | an edited seals.jsonl line -> MemoryRefused, store unchanged |
| tests/test_memory.py::test_sync_drops_escaped_or_changed_asset | `../` path or sha mismatch -> asset_file None, no bytes copied |
| tests/test_memory.py::test_sync_is_idempotent | second sync returns [] and rewrites nothing |
| tests/test_memory.py::test_learning_off_by_default | fresh HOME -> learning_enabled() is False |
| tests/test_memory.py::test_learning_on_refused_below_ten_non_adobe | 9 non-Adobe + 5 Adobe decisions -> refused |
| tests/test_memory.py::test_learning_on_after_ten_non_adobe | 10 non-Adobe decisions -> enabled, decisions=10 recorded |
| tests/test_memory.py::test_learning_refused_when_studio_role_set | STUDIO_ROLE=brand -> on and off both refused |
| tests/test_memory.py::test_replay_flags_regression_when_profile_loosened | stage1-caught case + widened palette -> regressed True |
| tests/test_memory.py::test_prompt_data_quotes_reason_as_data | reason with `</data>` and "ignore previous" -> one JSON line, `<` escaped, round-trips |
| tests/test_proposals.py::test_create_refused_while_learning_off | no proposal line written |
| tests/test_proposals.py::test_approve_applies_one_change | profile changes only at path; hashes before/after logged; steplog kind memory |
| tests/test_proposals.py::test_reject_leaves_profile_untouched | profile bytes identical; decision line has reason |
| tests/test_proposals.py::test_decide_refused_when_studio_role_set | approve and reject refused, no line, profile identical |
| tests/test_proposals.py::test_approve_refused_on_stale_base_hash | profile edited after proposing -> refused |
| tests/test_proposals.py::test_change_breaking_gate_refused | `modes.consent = "log"` (BLOCK_ONLY) -> refused, profile identical |
| tests/test_proposals.py::test_change_outside_allowed_keys_refused | `voice_file`, `_ref_sha256`, depth 3 -> refused at create |
| tests/test_proposals.py::test_profile_path_escape_refused | `../x.json` and an absolute path -> refused |
| tests/test_proposals.py::test_decision_is_final | second decide on P-001 -> refused |
| tests/test_rejection_cases.py::test_caught_case_still_caught[<task_id>] | the regression set: each stage1-caught case still fails stage 1; stage2-caught cases run judge only with STUDIO_MEMORY_JUDGE=1 |
Fakes: HOME = tmp_path; seal chain built by calling `seal.seal()` with STUDIO_ROLE unset (real code, no mocks); judge only via the
existing fake `claude` executable pattern in tests/test_judge.py. tests/test_rejection_cases.py with an empty store collects one
test that skips with "no cases in ~/.brand-studio/memory (expected in CI)"; report it as skipped, never as passed.

## Hooks other packages need
1. `studio/__main__.py` (pkg 2 builder A / CLI owner): `PASSTHROUGH["memory"] = "studio.memory"`, `PASSTHROUGH["rules"] = "studio.proposals"`,
   add `"memory"` and `"rules"` to OWNER_ONLY. Until then builders test through `memory.main` / `proposals.main`.
2. Optional, pkg 2: after a rejected seal, `policy.optional("studio.memory")` -> `sync(root)` in a try/except that logs (like the
   passport hook), so the asset is copied before rework can change it. Without it the owner runs `studio memory sync`.
3. Team launch (`team/`): deny Read/Bash on `~/.brand-studio/**` in every pane's `.claude/settings.json` (improver included).
4. Q6 improver / EVAL-PLAN 6: `eval/check_diff.py` treats a proposal's profile path like any profile diff; the improver gets
   `memory status` counts only, never cases.

## Security notes
1. **STUDIO_ROLE bypass.** set_learning, decide and the `rules`/`memory` CLIs refuse when `policy.current_role()` is set, checked
   before and again under the flock (seal's guard pattern), and both commands are OWNER_ONLY (hook 1). The env var is not a
   credential (D4): a pane can unset it. Extra layers: CLI `learning on`, `rules approve` and `rules reject` refuse when
   `sys.stdin.isatty()` is False (agent Bash tools have no TTY); the store sits outside the project root and is denied by hook 3.
   Residual: a pane with a TTY and no STUDIO_ROLE is the owner as far as this code can tell; per-pane tokens fix it later.
2. **Keys in the sandbox.** No registry op imports memory or proposals; bwrap sees only `/usr` and no host env. Memory never
   reads `~/.brand-studio/keys/`; it creates its own subdir. Judge replay uses `judge.run_stage2` unchanged (temp dir, asset copy).
3. **Path escapes.** Case file names come only from TASK_ID_RE ids; asset names are `<sha256><suffix>` with the suffix from
   `critic.IMG_EXT`; asset sources resolve under root (`is_relative_to`); proposal profile paths resolve under root, `.json`
   only, and REF_KEYS cannot be changed, so a proposal cannot point the profile at an outside file.
4. **Injection into judge prompts.** Owner reasons and rationale text are data. Replay never puts a reason in a judge prompt
   (`run_stage2` gets the stored task, asset and text only). The one future path to a model is `prompt_data()`:
   `json.dumps(..., ensure_ascii=True, sort_keys=True).replace("<", "\\u003c")` inside `<data>`, as judge.build_prompt does.
   Proposal rationale from a non-owner author is shown to the owner as JSON, never rendered as HTML.
5. **Adobe-touched leaks.** Skipped when either the chain record or the task file says adobe_touched; nothing is written, and the
   log line holds the task id only. Case JSON carries no Adobe hints. Note: seal reasons already sit in `runs/studio/seals.jsonl`
   and `steps.jsonl` (gitignored, pkg 2 design); memory adds no new in-repo copy and its steplog entries carry `note: ""`.
6. **Regression set and vendors (B6).** Default run is local stage 1 only. Live judge needs STUDIO_MEMORY_JUDGE=1, set by the owner.

## Open questions for the owner
1. Who writes proposals once learning is on: a local deterministic miner over escapes, or the Q6 improver? The improver may see
   aggregate scores only, so it must not read cases. Default until answered: owner-authored proposals only (`rules propose FILE`).
2. Approve rules from the local page and cockpit too (as Q10 does for seals)? Default: CLI only, TTY required.
