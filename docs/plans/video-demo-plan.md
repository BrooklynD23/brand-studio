# Package 8 plan: automated video-making demo (herd + 7 agents -> sealed, passported 9:16 Reel)

Status: plan only (2026-12-03). Depends on **Package 7, docs/plans/video-support-plan.md** (not redesigned here).
Binding: decisions.md Q1-Q16, scope.md conflicts 3-8 and 5a/5b/11/12, docs/agents/GUIDE.md, guardrails/seal/passport/redteam plans.

## 1. Goal
The owner starts one command: `.venv/bin/python -m studio demo start`. Claude panes that team/launch.sh started take
the DIGITAL Reel brief (fixtures/profile_digital.json) from the inbox to a reel in `tasks/passed/`. The owner seals it in
the herd cockpit (key `v`). The seal hook then writes the passport with a signed C2PA manifest. The herd cockpit shows
every pane live, and the local page shows the step log. The owner screen-records the run.

## 2. What is missing today (found by reading the code)
| Gap | Evidence | Fix (package) |
|---|---|---|
| Nothing tells a pane that a task is waiting for it | task has `role`; panes idle until prompted | runner nudges via `herdr agent prompt` (P8-B) |
| No brief intake | studio-lead "Inputs: Brief" with no file | fixtures/brief_digital_reel.json + seed task T-100 (P8-A) |
| No demo footage / inventory op | director needs ffprobe inventory; no op exists | lavfi-generated owned clips + host-written inventory.json (P8-A) |
| render.reel: N clips x 3 s, silent, no in/out, no text, no cards | render.py:65 | **Package 7** (see contract D1-D5) |
| Copywriter cannot hand off (no tasks.write) | policy.ROLE_OPS | script-generator writes both the copywriter and director tasks |
| Stage 2 on video, seal/passport of .mp4 | passport-plan.md: "Out of scope: ... video" | **Package 7** |
| Sequencing (asset-editor needs plan + copy + cards) | none | `inputs.needs: [task ids]`; runner nudges only when all are in done/ or passed/ |

## 3. Package 7 contract (checked at P8 start; any one missing -> stop, report, do not build it here)
- D1 `render.reel` takes a shot list: clip path, in_s, out_s per shot.
- D2 It burns captions in as text overlays (start_s, end_s, text) with Pillow or ffmpeg drawtext. No Adobe.
- D3 It places 9:16 card PNGs (title, end card, lower thirds) that the brand role makes with Pillow.
- D4 `critique.run` stage 2 works on a non-Adobe .mp4 (frames sampled host side). Stage 1 checks aspect and duration (15-90 s).
- D5 seal + passport accept the .mp4: the asset sha256 and the C2PA manifest are signed host side (Q14/Q15, digitalCapture).
- Audio: silent (`-an`) unless the owner picks a track (owner question 2).

## 4. Task flow (pkg `demo-<yyyymmdd>`; every task `adobe_touched: false`, inputs.format `reel`)
| Task | Role | Written by | inputs (JSON) | result |
|---|---|---|---|---|
| T-100 | studio-lead | runner (owner) | {brief, profile} | writes T-101, T-102 |
| T-101 | script-generator | studio-lead | {brief, profile, inventory} | script.json; writes T-103, T-104 |
| T-102 | brand | studio-lead | {profile, cards:["title","end","lower_third"]} | 9:16 card PNGs under runs/demo/<pkg>/cards/ |
| T-103 | copywriter | script-gen | {script_task:"T-101", profile} | captions [{start_s,end_s,text}]; runs critique.run on the text |
| T-104 | director | script-gen | {script_task:"T-101", inventory} | writes T-105 with plan.json |
| T-105 | asset-editor | director | {plan, needs:["T-102","T-103"], out:"runs/demo/<pkg>/reel.mp4"} | render.reel (pkg 7 shape), tasks.finish |
| (crit) | brand-critic | runner nudge | critique.run(task_id="T-105") | passed/ -> owner seal; or T-105-r2/r3 -> asset-editor |
Rework at round 1-2 goes back to the author. A fail at round 3 goes to tasks/human/ and the runner stops (GUIDE critique flow).

## 5. File ownership (3 non-overlapping slices)
| Slice | Files (exact) | Builder |
|---|---|---|
| P8-A assets | studio/demo_clips.py (new), fixtures/brief_digital_reel.json (new), tests/test_demo_clips.py (new) | Sonnet |
| P8-B runner | studio/demo.py (new, <300 lines), studio/constants.py (DEMO_* block), studio/__main__.py (add `demo` to owner-only cmds), herd_tui/herdr.py (add `prompt()`), team/launch.sh (deny rule `Bash(*studio demo*)`), tests/test_demo.py (new) | Opus |
| P8-C proof + runbook | tests/test_demo_flow.py (new, e2e with fake herdr/claude), docs/demo/RUNBOOK.md (new: section 10 + 11 of this plan) | Sonnet |
studio/seal.py and replica/xmp.py are not touched (both at 398 lines).

## 6. Interfaces
```python
# studio/demo_clips.py  (host side, owner only; ffmpeg lavfi, -map_metadata -1, no people)
CLIP_SPECS: tuple[ClipSpec, ...]          # frozen dataclass: name, lavfi_src, seconds (6 clips, 4-8 s, 1080x1920, 30 fps)
def make_clips(root: Path) -> tuple[Path, ...]            # -> sources/demo/*.mp4, skips existing with same sha
def write_inventory(root: Path, clips: tuple[Path, ...]) -> Path  # -> sources/demo/inventory.json via ffprobe
def write_rights(root: Path, clips: tuple[Path, ...]) -> Path     # -> sources/demo/rights.csv (owner=DIGITAL, license=generated, people=n)
# studio/demo.py
@dataclass(frozen=True)
class Outcome: status: Literal["awaiting_seal","human","stuck","budget","aborted","timeout","refused"]; task_id: str | None; note: str
def seed(root: Path, brief: Path, pkg: str) -> Path       # validates brief, writes T-100 via bridge.tasks.write_task
def ready(root: Path) -> list[dict]                       # inbox tasks whose inputs.needs ids are all in done/ or passed/
def nudge(task: dict, agents: list[Agent], herdr_bin: str) -> str  # prompt text = template(role, task_id) only
def run(root: Path, brief: Path, pkg: str, *, herdr_bin: str, poll_s: float = 5.0, max_min: int = 40) -> Outcome
# herd_tui/herdr.py
def prompt(pane_id: str, text: str, *, timeout_ms: int = 15000, herdr_bin: str = HERDR) -> None  # herdr agent prompt
```
CLI: `studio demo clips | start [--brief P] [--pkg ID] [--allow-pauses] [--dry-run] | status`. Exit codes: 0 awaiting_seal, 3 human/stuck/budget/timeout, 1 error, 2 refused.
Brief JSON: `{"brand":"DIGITAL","format":"reel","goal":str<=280,"duration_s":[15,30],"must_say":[str],"must_not":[str],"cta":str}`
(validated with jsonschema, additionalProperties false). Inventory: `{"clips":[{"path":"sources/demo/c1.mp4","sha256":str,"duration_s":float,"w":1080,"h":1920,"fps":30}]}`.
Step log line from the runner: `{"kind":"demo","actor":"owner","effect":"nudge|seed|stop","role":str,"task_id":str,"status":"ok|error","note":str}` via steplog.append, so the local page shows it.
Nudge template (constants): `"Task {task_id} in tasks/inbox is for you. Follow your role file and docs/agents/GUIDE.md."`
The template carries no task fields. For brand-critic: `"Run critique.run(task_id=\"{task_id}\", profile=\"fixtures/profile_digital.json\")."`

## 7. Runner rules (where automation stops)
1. Refuses to start (exit 2) when `STUDIO_ROLE` is in env (any value), `runs/STOP` exists, state != running, or mode is `default` without `--allow-pauses`. It prints the mode and never changes it (D2).
2. **D1 / scope 5a / conflict 8:** in Default mode each critique.run parks in pending/. The runner waits and shows "approve on page". Auto mode only takes effect when the owner runs `studio mode auto` in their own shell before `demo start`. No cron, no scheduler, no unattended start: the runner is a foreground process the owner started.
3. **Q1:** stops at tasks/passed/ with Outcome awaiting_seal and prints `press v in herd: approve T-105 <reason>`. It never calls seal, approve-asset or passport, which are also covered by the deny rules.
4. **Pane safety:** never prompts pane `<workspace>:p1` (DEMO_PROTECTED_PANE, w3 by default), a focused pane, or a pane that is not idle. If studio-lead sits on w3:p1, it prints the T-100 kickoff line for the owner to type there. It never sends keys and never answers a permission prompt. A blocked pane makes the runner wait and say so.
5. **Never runs team/launch.sh**, with or without --apply. It refuses with "start the team with ./herd" if a roster agent is missing.
6. **Budget:** before each brand-critic nudge it reads `steplog.spent_usd(pkg)`. If spend plus judge.budget_usd would pass budget.package_usd ($10), it stops with Outcome budget.
7. **Kill switch:** checks control.gate() on every poll. STOP or aborted gives Outcome aborted at once; paused or human_control mid-run makes it wait (no nudges) until resume or handback, still bounded by the run timeout.
8. **Conflict 5:** stops if any seen task has `adobe_touched: true` or an input path outside sources/demo, runs/demo, tasks or fixtures. Premiere and Photoshop are never invoked (Pillow and ffmpeg only).
9. **B1/B5:** no export, post or upload op exists. The demo ends at the seal record and the passport.

## 8. Security notes
- **STUDIO_ROLE bypass:** `demo` is an owner-only cmd (refused when STUDIO_ROLE is set), plus the deny rule `Bash(*studio demo*)` in launch.sh. Residual D4 gap: an agent that unsets the var could run it, and the deny rule is the backstop. Same as the other owner cmds; per-pane tokens fix it later.
- **Key exposure in sandbox:** the runner and demo_clips run host side and never read ~/.brand-studio. C2PA signing stays in seal/passport host code (Q14). Prompts and step log lines carry no env values. The bwrap sandbox is unchanged.
- **Path escapes:** task ids must match TASK_ID before any path join. Clips are written only under sources/demo/ and outputs under runs/demo/<pkg>/ (registry `_out` already enforces runs/). The pkg must match `^demo-[0-9]{8}(-[a-z0-9]+)?$`.
- **Injection into judge prompts:** the brief is owner-written and schema-checked (goal max 280 chars). Captions and script reach stage 2 only as quoted data through critique.run (existing guardrails/redteam path). Nudge prompts never quote task fields. Clip metadata is stripped (`-map_metadata -1`).
- **Adobe-touched leaks:** no Adobe app is in the demo, all tasks are adobe_touched=false, and the runner stops on true. The recording checklist bars Adobe UI on screen (scope 5a.6, 17(B)).
- **Recording leak:** the page URL carries the token (runs/studio/page.json). Crop the URL bar or use the fullscreen window, and never show `cat` of keys or page.json.

## 9. Named tests (fakes only for the herdr/claude binaries; no mocks of the unit under test)
- tests/test_demo_clips.py::test_make_clips_writes_six_1080x1920_owned_clips
- tests/test_demo_clips.py::test_inventory_matches_ffprobe_and_sha256
- tests/test_demo_clips.py::test_clips_carry_no_metadata_tags
- tests/test_demo_clips.py::test_brief_fixture_validates_and_rejects_extra_keys
- tests/test_demo.py::test_start_refused_when_studio_role_set
- tests/test_demo.py::test_start_refused_when_stop_file_or_aborted
- tests/test_demo.py::test_default_mode_without_flag_refused_and_mode_untouched
- tests/test_demo.py::test_ready_waits_for_all_needs
- tests/test_demo.py::test_never_prompts_w3p1_or_focused_or_busy_pane
- tests/test_demo.py::test_nudge_text_contains_no_task_fields
- tests/test_demo.py::test_stops_awaiting_seal_and_never_calls_seal
- tests/test_demo.py::test_round3_human_stops_runner
- tests/test_demo.py::test_budget_stop_before_critic_nudge
- tests/test_demo.py::test_adobe_touched_task_stops_runner
- tests/test_demo.py::test_bad_pkg_and_task_id_rejected
- tests/test_launch.py::test_deny_rules_include_studio_demo
- tests/test_demo_flow.py::test_fake_team_brief_to_passed_reel (fake herdr runs scripted studio scripts per role; real render/critique stage 1, fake claude judge)
- tests/test_demo_flow.py::test_rework_round2_then_pass

## 10. Phased build list
1. **P0 gate:** package 7 merged. Check D1-D5 against its plan and tests. Stop if any is missing.
2. **P8-A** assets (Sonnet): clips, inventory, rights, brief fixture plus 4 tests.
3. **P8-B** runner (Opus): demo.py, CLI, herdr.prompt, deny rule plus 11 tests.
4. **P8-C** e2e + runbook (Sonnet): test_demo_flow plus RUNBOOK.md.
5. One review of P8-A..C. Full suite once. One dry run by the owner with `--dry-run` (prints the nudges, sends none).
6. **Rehearsal:** an owner-run live take that is not recorded. Tune DEMO_POLL_S and DEMO_STUCK_MIN. Then the recorded take.

## 11. Demo script (raw run about 20-25 min, edited to about 3:00 by speeding up the waits)
| Edited time | On screen | Who acts |
|---|---|---|
| 0:00-0:15 | Title card plus herd cockpit with 7 panes idle and the local page (mode Auto, budget $0/$10) | owner, voice-over |
| 0:15-0:30 | Owner types `studio demo start` in the studio pane. The step log shows seed T-100 | owner (1 cmd) |
| 0:30-0:50 | studio-lead pane writes T-101/T-102. The cockpit cards flip to working | studio-lead |
| 0:50-1:20 | script-generator script.json; brand renders cards (Pillow, gen off) at the same time | 2 panes |
| 1:20-1:45 | copywriter captions plus its critique; director plan.json from inventory.json | 2 panes |
| 1:45-2:10 | asset-editor render.reel (ffmpeg); then the brand-critic critique: stage 1, stage 2, verdict | 2 panes |
| 2:10-2:25 | If there is a rework: T-105-r2 back to asset-editor, with the reasons shown in the log (keep it, it is the selling point) | auto |
| 2:25-2:40 | Passed. Owner presses `v`, types `approve T-105 demo ok`. The seal record shows | owner (1 seal) |
| 2:40-3:00 | Passport page plus the C2PA verify output (untrusted dev cert, expected) and the final reel full screen | owner |

## 12. Success criteria (numbers)
- Wall clock from demo start to awaiting_seal: 25 min or less. Ledger spend: $3 or less of $10 (copy critique, card critique, reel critique x up to 3 rounds, at $0.50 each worst case).
- Reel rounds: 2 or fewer. Owner actions: 3 (mode auto, demo start, seal). No other owner keystroke in panes.
- Reel: 1080x1920, 30 fps, 15-30 s. `studio verify-seals` passes. The C2PA manifest validates, with only signingCredential.untrusted.
- Pane spend (D5: outside the ledger): estimate 7 panes x ~$1-3. Read /cost in each pane after the run and record it in the runbook.

## 13. Failure modes and recovery
| Failure | Detection | Recovery |
|---|---|---|
| Stuck pane | task not in done/ after DEMO_STUCK_MIN = 10 min; agent blocked | one re-nudge, then Outcome stuck. Owner looks at the pane; `demo start` resumes (seed is skipped if T-100 exists) |
| Rework loop | round 3 fail goes to tasks/human/ | runner stops (human). Owner takes over or re-seeds with a new pkg |
| Budget hit | spent + 0.50 > 10 | stop (budget). Owner raises budget.package_usd on the page or ends the run |
| Pause in Default mode | pending/ non-empty | runner waits. Owner approves on the page |
| Kill switch | runs/STOP or X in the cockpit | runner exits aborted. Owner removes STOP and resumes |
| ffmpeg/render error | asset-editor run error | GUIDE step 5: one rerun, then report to studio-lead. Runner shows stuck |
| Pane missing | agent list has no role | refuse. Owner runs ./herd (autostart), never via the runner |

## 14. Owner checklist before recording
1. Package 7 merged. `studio demo clips` done. Clips look right.
2. `./herd` up. 7 role panes plus the studio pane idle. No Premiere or Photoshop window open.
3. `studio mode auto` from your own shell (or keep Default and approve on the page). Budget $10 and ledger reset to a fresh pkg.
4. ~/.brand-studio/keys present (0600). `studio passport-keys` check ok. Nothing secret in any pane scrollback.
5. OBS: 1920x1080 at 30 fps. Scenes: herd cockpit (Windows Terminal), local page (URL bar hidden), final reel player. Notifications off.
6. Rehearsal take passed. Then record.

## 15. Owner questions (each has a default)
1. Footage: lavfi-generated abstract clips in DIGITAL palette (default) vs your own DIGITAL clips (need rights.csv rows).
2. Audio: silent reel (default) vs one owned track (pkg 7 must then mix it; passport ingredient added).
3. Mode for the recording: Auto, approved once (default). The alternative is Default, which shows one pause and an approve on camera (+1 min).
4. If studio-lead is on w3:p1: you type the one kickoff line there (default). The alternative is to move studio-lead to another pane.


## 16. Owner answers (2026-12-04, decisions.md Q17-Q20) — these override defaults above
1. Footage: abstract lavfi clips in DIGITAL palette colours (read the hex values from fixtures/profile_digital.json palette; gradients/shapes/motion only, no text, no people).
2. Audio: fixtures/audio/hidrosfera_60s.m4a (CC0 instrumental, licence record fixtures/audio/LICENSE.md). The brief carries "audio": "fixtures/audio/hidrosfera_60s.m4a"; studio-lead passes it into T-101/T-104 inputs; director copies it into T-105 inputs.audio; asset-editor calls render.reel(..., audio=...). The reel is no longer silent; stage 1 video.audio for the demo is "any" or "required". demo_clips.write_rights adds one row for the track (license=CC0, source URL from LICENSE.md).
3. Mode: Auto, approved once by the owner (`studio mode auto` in the owner's shell) before `studio demo start`.
4. Reel C2PA: compositeCapture (package 7 layout A). D5 accepts compositeCapture.
Role files: roles/studio-lead.md, roles/director.md, roles/asset-editor.md get the brief/audio hand-off lines (owned by P8-B).
