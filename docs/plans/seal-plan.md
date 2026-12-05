# Approval Seal plan: stage 3 owner approve/reject, hash-linked record (package 2)

Date 2026-11-27. Binding: decisions.md Q1, Q9, Q10 (and Q14/Q15 for the pkg 3 hook); novelty-plan #1; scope conflict 5.
Out of scope: passport/C2PA (pkg 3), rejection learning (pkg 5), profile-hash pinning (guardrails open question 3).

## Goal
1. The owner approves or rejects one task per action (no batch) from the CLI, the local page or the herd cockpit.
   All three call one function, `studio.seal.seal()`, which writes one record to an append-only, hash-linked chain.
2. Sealable: tasks in `tasks/passed/` and `tasks/human/` (Adobe-touched included). The task file moves to
   `tasks/approved/<id>.json` or `tasks/rejected/<id>.json` (task + `"seal"` record). Chain: `runs/studio/seals.jsonl`.
3. Seal recomputes the asset sha256 and refuses if it differs from the sha the verdict recorded at critique time.
4. Owner-only: refused when STUDIO_ROLE is set, inside `seal()` itself. No sandbox op exists; `studio/registry.py` is untouched.
5. Rejections carry the owner's reason and `adobe_touched`, so pkg 5 reads them and skips Adobe ones.

## File ownership (no file is in two slices)
| Builder | May edit | May create |
|---|---|---|
| A: core + CLI | `studio/constants.py` (add constants below), `studio/__main__.py`, `bridge/tasks.py` (TASK_FOLDERS only) | `studio/seal.py`, `tests/test_seal.py` |
| B: page | `studio/page.py`, `studio/page.html` | `tests/test_seal_page.py` |
| C: cockpit | `herd_tui/autostart.py`, `herd_tui/app.py`, `herd_tui/plain.py`, `tests/test_herd_tui.py` | none |
Order: A first (B and C code against the signatures below in parallel, and run tests after A merges).
Outside pkg 2: `bridge/critique.py` (pkg 1 builder C) gets the asset-sha hook below. Nobody edits `studio/registry.py` or `studio/policy.py`.

## Interfaces

### studio/constants.py (builder A adds)
```python
SEALS_REL = STUDIO_REL / "seals.jsonl"          # the chain; flock target
APPROVED_REL = Path("tasks") / "approved"
REJECTED_REL = Path("tasks") / "rejected"
SEALABLE_DIRS = ("passed", "human")
SEAL_DECISIONS = ("approved", "rejected")
SEAL_GENESIS = "0" * 64                          # prev of the first record
SEAL_REASON_MAX = 500
TASK_ID_RE = r"^T-[0-9]{3,}(-r[23])?$"           # same as bridge/task_schema.json id
SESSION_RE = r"^[a-z0-9][a-z0-9_-]{0,47}$"       # same as studio/registry.py SESSION
```
Also: `STEP_KINDS` gains `"seal"`; `TASK_DIRS` gains `"approved", "rejected"`. `bridge/tasks.py TASK_FOLDERS` gains the same two,
so `_refuse_existing` stops a new task from reusing a sealed id.

### studio/seal.py (builder A, < 400 lines, stdlib + studio.policy/steplog only)
```python
class SealRefused(ValueError): """Owner-facing reason the seal did not happen."""

@dataclass(frozen=True)
class Verdicts:
    stage1: dict | None; stage2: dict | None; profile_hash: str | None; asset: dict
    @classmethod
    def of(cls, task: dict) -> "Verdicts": ...  # from task["critic"]; SealRefused if critic or critic["asset"] missing

def seal(root: Path, task_id: str, decision: str, reason: str = "", actor: str = "owner",
         *, source: str = "cli") -> dict:
    """Seal one task; returns the chain record (plus "passport" or "passport_error", not hashed)."""
def records(root: Path) -> list[dict]:          # every chain record, oldest first
def verify(root: Path) -> list[str]:            # problems; [] = intact chain
def queue(root: Path) -> list[dict]:            # sealable tasks: {"id","folder","pkg","adobe_touched","status","reasons","asset_path"}
def main(argv: list[str], root: Path) -> int:   # used by studio/__main__.py
```
`seal()` steps, all under `fcntl.flock(LOCK_EX)` on `SEALS_REL` (opened O_RDWR|O_APPEND|O_CREAT, 0600, like steplog.append):
1. `policy.current_role() is not None` -> SealRefused("approve-asset is owner-only (STUDIO_ROLE=...)"). Checked before the lock too.
2. Validate: task_id matches TASK_ID_RE; decision in SEAL_DECISIONS; reason is str, <= SEAL_REASON_MAX, no control chars
   (`\n` allowed); rejected needs a non-empty reason.
3. Refuse if any chain record already has this task_id (sealed once, final). ponytail: O(n) scan, index if the chain grows past ~10k.
4. Find `tasks/{passed,human}/<id>.json`; `validate_task`; `Verdicts.of`.
5. Asset recheck: `asset["kind"] == "file"`: resolve `root / asset["path"]`, refuse if not `is_relative_to(root.resolve())`, not a
   regular file, or sha256 differs from `asset["sha256"]` ("asset changed since critique: re-run critique.run").
   `"text"`: no file to recheck; record the stored sha as is (see security note 6).
6. Replica: `session = task["inputs"].get("session")`; if it matches SESSION_RE, sha256 of `runs/replica/<s>/steps.json` (None if absent).
7. Build the record, `sha = sha256(canonical(record without "sha"))`, append one line, `os.rename` the task file to approved/ or rejected/
   as `{**task, "status": decision, "seal": record}` (write new file exclusive, then unlink old, inside the lock).
8. After the lock: `steplog.append({"kind": "seal", "actor", "target": task_id, "effect": decision, "out_sha256": asset sha,
   "pkg", "task_id", "note": reason, "status": "ok"})`; then the passport hook (approved only). Logging, no print.
canonical(x) = `json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()` (same as critic.profile_hash).

`verify()` problems (one string each): bad JSON line, seq not 1..n, prev != previous sha (first: SEAL_GENESIS), sha recompute mismatch,
duplicate task_id, an approved/rejected task file whose `seal.sha` is not in the chain.

### Seal record JSON (one chain line; also `task["seal"]` in approved/rejected files)
```json
{"seq": 7, "prev": "<64 hex of record 6 sha, or 64 zeros>", "task_id": "T-012", "pkg": "spring",
 "decision": "rejected", "reason": "logo too small", "actor": "owner", "time": "2026-11-27T10:02:11+0000",
 "source": "page", "from_folder": "passed", "adobe_touched": false,
 "asset": {"kind": "file", "path": "out/spring/T-012.png", "sha256": "<64 hex>"},
 "replica": {"session": "demo-edits", "steps_sha256": "<64 hex or null>"},
 "stage1": {"<stage 1 verdict, guardrails-plan shape>": "..."},
 "stage2": {"<stage 2 verdict, guardrails-plan shape; null for Adobe-touched and stage-1-routed tasks>": "..."},
 "profile_hash": "sha256:<64 hex>", "sha": "<64 hex over every field above>"}
```
`source` is one of `"cli"`, `"page"`, `"cockpit"` (seal() takes it as a keyword: `seal(..., source="cli")`, default "cli").

### CLI (builder A, studio/__main__.py)
- `studio approve-asset T-012 [--reason TEXT]`, `studio reject-asset T-012 --reason TEXT`: exactly one positional id (Q1: no batch).
  Output: the record as JSON, exit 0; SealRefused -> stderr + exit 2 (existing Refused path).
- `studio seal-queue` (JSON list), `studio verify-seals` (exit 0 intact, 1 with problems printed).
- `approve-asset` and `reject-asset` join `OWNER_ONLY`; queue and verify are read-only.
- Seal ignores pause/human_control/aborted: it is an owner action, not an agent op (control.gate guards agent ops).

### Page (builder B)
- `GET /api/state` adds `"seal_queue": seal.queue(root)` and `"seal_problems": seal.verify(root)`.
- `POST /api/seal` body `{"id": "T-012", "decision": "approved"|"rejected", "reason": "..."}` ->
  `seal.seal(root, id, decision, reason, actor="owner", source="page")`. SealRefused -> 400 with its text (BadRequest path).
- page.html: one row per queued task with Approve / Reject buttons and a reason input; Reject disabled while reason is empty;
  no "approve all". Adobe-touched rows show "Adobe-touched: human review only". No image preview (keep pages text-only for now).
- Token, Host, Origin, rate limit: existing `_refusal` covers the new route unchanged.

### Herd cockpit (builder C)
- `herd_tui/autostart.py`: `seal_line(line: str) -> str` parses `approve <id> [reason...]` / `reject <id> <reason...>`, runs
  `[sys.executable, "-m", "studio", "approve-asset"|"reject-asset", id, "--reason", reason]` with the env UNCHANGED
  (unlike abort_studio, do not strip STUDIO_ROLE: an approve must not escalate), returns one status line. `queue_line() -> str`
  runs `studio seal-queue` and summarises "3 to seal: T-012, T-014, T-015 (Adobe)".
- plain.py: commands `approve <id> [reason]`, `reject <id> <reason>`, `seals` (queue_line) in `_command`; help lines added.
- app.py: key `v` (unbound today) opens a one-line text prompt (curses.echo + getstr, like the y/n prompt state flag);
  Enter passes the line to `seal_line`, Esc cancels; result goes to `self.change`. Help text lists it.
- Tests use tests/fixtures/fake_herdr only; a fake `studio` is not needed: tests run the real CLI against a tmp root.

### Hook into bridge/critique.py (pkg 1 builder C owns it)
Record what the verdict saw on every routed critic dict (route_review, and route_human critic=):
```python
def _asset_ref(root: Path, image: Path | None, text: str | None) -> dict:
    # {"kind": "file", "path": image.resolve().relative_to(root.resolve()).as_posix(), "sha256": hexdigest of bytes}
    # or {"kind": "text", "path": None, "sha256": sha256(text.encode()).hexdigest()}
critic = {**verdict, "asset": _asset_ref(root, image, text)}
```
Tasks routed before this lands have no `critic.asset`: seal refuses them ("re-run critique.run"). No backfill.

## Hooks other packages need
1. Pkg 3 passport: after a successful `approved` seal, `mod = policy.optional("studio.passport")`; if present,
   `mod.build(root: Path, record: dict) -> Path`. A raise is logged and returned as `"passport_error"`; the seal stands
   (the owner's decision is the durable part; pkg 3 adds `studio passport T-012` to rebuild). Absent module: no-op.
2. Pkg 5 rejection memory: `[r for r in seal.records(root) if r["decision"] == "rejected" and not r["adobe_touched"]]`.
3. Pkg 1 critique: the `critic.asset` hook above.
4. Herd alerts (EVAL-PLAN 7 row 9): a non-empty `verify()` is an alert source; cockpit `seals` shows it.

## Named tests
| Test | Proves |
|---|---|
| tests/test_seal.py::test_approve_passed_task_moves_file_and_chains_record | record fields, task in approved/, gone from passed/, seq 1, prev = genesis |
| tests/test_seal.py::test_reject_needs_reason_and_records_adobe_flag | empty reason refused; Adobe human task rejected with reason, adobe_touched true, stage2 null |
| tests/test_seal.py::test_changed_asset_refused | 1 byte changed after critique: SealRefused, task stays in passed/, chain unchanged |
| tests/test_seal.py::test_asset_path_escape_refused | `../x.png` and a symlink out of root: SealRefused |
| tests/test_seal.py::test_role_set_refuses_every_entry | STUDIO_ROLE=asset-editor: seal() raises, CLI exits 2; chain empty |
| tests/test_seal.py::test_task_sealed_once | second approve (or reject) of the same id refused |
| tests/test_seal.py::test_verify_detects_edit_reorder_and_drop | parametrized: edit a reason, swap 2 lines, delete line 1: each gives a problem |
| tests/test_seal.py::test_concurrent_seals_do_not_fork_chain | 2 subprocesses seal 2 tasks at once, plus 2 racing on 1 task: verify() == [], exactly 1 wins the race |
| tests/test_seal.py::test_cli_takes_one_id_only | `approve-asset T-001 T-002` exits 2 (no batch, Q1) |
| tests/test_seal.py::test_passport_hook_failure_keeps_seal | a fake studio.passport module on sys.path that raises: record returned with passport_error, chain intact |
| tests/test_seal.py::test_no_sandbox_op_can_seal | no REGISTRY op name contains seal/approve; a sandbox script cannot import studio.seal into effect (chain empty) |
| tests/test_seal_page.py::test_page_seal_writes_same_chain_as_cli | one page POST + one CLI approve: 2 records, one chain, source page/cli |
| tests/test_seal_page.py::test_page_seal_needs_token | POST /api/seal without the token: 401, chain empty |
| tests/test_herd_tui.py::test_cockpit_approve_line_seals_task | `seal_line("approve T-001 ok")` against a tmp root seals it; status line names T-001 |
| tests/test_herd_tui.py::test_cockpit_keeps_studio_role | with STUDIO_ROLE set, `seal_line` reports the owner-only refusal (no env stripping) |
Fixtures: tasks written straight into a tmp root (`tasks/passed/`, `tasks/human/`) with a `critic` carrying `asset`; no judge or claude call.
Proof: each builder runs its own test files; A runs `.venv/bin/python -m pytest tests -q` once after B and C merge.

## Security notes
1. **STUDIO_ROLE bypass.** The guard sits inside `seal()`, so CLI, page and cockpit all hit it. It is env-based (D4): a pane can
   `unset STUDIO_ROLE` and run `studio approve-asset`. Same known gap as mode changes until per-pane tokens/OS users exist.
   The cockpit never strips STUDIO_ROLE for seals. No sandbox op seals (registry unchanged; test pins it).
2. **Page token not fully protected.** Panes run as the owner's OS user, so a pane can read `page.json` (0600, same user) and POST
   `/api/seal`. The token stops other users and browsers, not our own agents. Fix later: per-pane OS users or tokens. Until then the
   chain's `source` + step log show every seal; the owner checks `studio seal-queue`/the page.
3. **Chain tamper scope.** sha links detect edits, reordering and drops by naive writers. A same-user agent could rewrite the whole chain
   consistently (no secret). Upgrade path: pkg 3 signs the chain head with the Q14 key in ~/.brand-studio/keys (host-only).
   Same limit for forged `tasks/passed/*.json` written directly to disk; the record keeps the stored verdict, so the forgery is visible.
4. **Key exposure in sandbox.** Seal runs host-side only; no new env reads; no key material in records; bwrap child sees nothing new.
5. **Path escapes.** task_id regex before any path join; asset path resolved and `is_relative_to(root)` (covers symlinks); session regex
   before joining `runs/replica/`.
6. **Text assets.** `kind: "text"` cannot be rechecked at seal time (the text is not stored as a file). Records say so via kind.
7. **Injection into judge prompts.** Seal sends nothing to any model. Reasons are capped, control chars refused, scrubbed in the step log;
   pkg 5 must still quote them as data in any prompt.
8. **Adobe-touched leaks.** Seal reads only local files; Adobe records keep `stage2: null` and `adobe_touched: true` so pkg 5 excludes
   them; the page shows no preview.

## Open questions for the owner (defaults apply until answered)
1. Is a seal final (default: yes, one record per task; to undo, re-run the task as a new id)? Alternative: allow a later
   superseding record, which pkg 3/5 must then resolve.
