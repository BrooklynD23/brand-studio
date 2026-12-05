# Package 7: video support (Reels through stage 1, stage 2, C2PA and the Edit Passport)

Date 2026-12-03. Binding: decisions.md Q3, Q4, Q8, Q13-Q16; scope conflicts 3-8, 5a item 6 (17(B)), 5b, 11, 12;
GUIDE.md; guardrails-, seal-, passport-, redteam-plan.md. Out of scope: Premiere plugin, video generation. Also serves package 8 contract D1-D5 (docs/plans/video-demo-plan.md section 3).
## Goal
`render.reel` builds a Reel from a shot list, with Pillow caption overlays, brand card PNGs and an optional owned
audio track (silent by default). The Reel then goes through the same pipeline as a post. Stage 1 checks duration, fps, audio, size,
palette and tone. Stage 2 judges a metadata-free keyframe contact sheet with k=3. The seal is unchanged. The passport
carries the reel, the contact sheet, clip hashes and a signed C2PA manifest with the clips as ingredients.
Adobe-touched reels still go to human review only.

## Verified facts (probed 2026-12-03 in the scratchpad, c2pa-python 0.39.0, ffmpeg host)
1. `Builder.sign(..., "video/mp4", ...)` works. Reader: state `Valid`, failure codes only `signingCredential.untrusted` (Q14).
2. `c2pa.opened` with only `componentOf` ingredients FAILS (`assertion.action.ingredientMismatch`: opened needs `parentOf`).
3. Valid shape A: `c2pa.created` (IPTC `compositeCapture`), then one `c2pa.placed` per clip
   (`ingredientIds: ["clip-i"]`, relationship `componentOf`), then `c2pa.edited`. Valid shape B: `c2pa.opened` on clip 0
   (`parentOf`), then `c2pa.placed` for the other clips. Plan uses A (owner Q1). The signed MP4 still ffprobes cleanly.
   A 9:16 PNG card added as a `componentOf` ingredient (`image/png`) with its own `c2pa.placed` also signs Valid.
4. Seal stores the critic `asset` dict verbatim (`studio/seal.py:162`): `asset.reel` reaches the chain record without
   touching seal.py (398 lines, frozen). The bwrap child has no project FS (`--tmpfs /tmp` only), so ffmpeg runs only in host ops.
5. Callers of the old `render.reel(clips, seconds_each)` form: `studio/registry.py:182`, `tests/test_render.py:40`,
   `tests/test_studio.py:181`. Decision: **migrate** to shots (no dual schema). C updates those 2 tests (intended change, said in PR).

## File ownership (order: A lands first, with constants and fixtures; B and C then run in parallel; no file in two slices)
| Slice | Files (exact) |
|---|---|
| A: frames + stage 1 | `studio/video_frames.py` (new, <= 200 lines), `critic.py`, `studio/constants.py`, `tests/video_fixtures.py` (new), `tests/test_video_frames.py` (new), `tests/test_critic.py` |
| B: stage 2 + C2PA + passport | `judge.py`, `bridge/critique.py`, `studio/c2pa_sign.py`, `studio/passport.py` (<= 330 lines, else new `studio/passport_reel.py`), `tests/test_judge.py`, `tests/test_critique.py`, `tests/test_c2pa_sign.py`, `tests/test_passport.py` |
| C: render.reel op (D1-D3, audio) | `render.py` (<= 300 lines), `studio/registry.py` (render.reel Op only), `tests/test_render.py`, `tests/test_studio.py` (line 181 call only), `roles/asset-editor.md` (op shape line), `docs/agents/GUIDE.md` (render row: `runs/reels/`) |
B's tests write reel records by hand (shape below): B does not wait on C. Sheet: 6 frames, 3x2 (no owner Q needed).

## Interfaces
### studio/constants.py (A adds; B and C import)
```python
FFPROBE_TIMEOUT_S = 30; FFMPEG_FRAME_TIMEOUT_S = 60; RENDER_TIMEOUT_S = 600
FFMPEG_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}      # no host keys reach ffmpeg/ffprobe
FFMPEG_SAFE = ("-nostdin", "-protocol_whitelist", "file", "-f", "mov")  # mov demuxer reads mp4+mov; refuses HLS/concat playlists
SHEET_FRAMES = 6; SHEET_COLS = 3; SHEET_TILE = (270, 480)       # full grid: no padding pixels skew palette shares
SHEET_NAME = "asset.png"                                         # fixed name in the judge workdir
REEL_REC_REL = RUNS_REL / "reels"                                # runs/reels/<reel_sha256>.json, written by the host op
ADOBE_MARKERS = ("adobe", "premiere", "after effects", "media encoder")
SOURCE_COMPOSITE_CAPTURE = IPTC + "compositeCapture"; REEL_INGREDIENT = "clip-{i}"; CARD_INGREDIENT = "card-{i}"
REEL_DURATION_S = (15, 90)        # D4: reel default when the profile sets no video.duration_s
REEL_MAX_SHOTS = 30; REEL_MAX_CAPTIONS = 40; REEL_MAX_CARDS = 10; REEL_MAX_S = 180; SHOT_MIN_S = 0.5
CAPTION_MAX_CHARS = 120; CAPTION_SIZE = 56; CARD_KINDS = ("title", "end", "lower_third")
AUDIO_DEMUXER = {".m4a": "mov", ".mp3": "mp3", ".wav": "wav"}   # forced -f per suffix, same playlist guard
```
### studio/video_frames.py (A, new)
```python
class VideoError(ValueError): ...
@dataclass(frozen=True)
class VideoInfo: width: int; height: int; duration_s: float; fps: float; has_audio: bool; tags: tuple[str, ...]  # display dims (rotation applied); tags lowercased, compared only
@dataclass(frozen=True)
class Sheet: frames: int; timestamps_s: tuple[float, ...]; sha256: str
def probe(video: Path) -> VideoInfo                       # ffprobe + FFMPEG_SAFE, timeout; VideoError on no video stream/timeout/bad JSON
def contact_sheet(video: Path, dest: Path, n: int = SHEET_FRAMES) -> Sheet  # t_i = (i+0.5)*dur/n; one ffmpeg -ss per frame into a private
    # TemporaryDirectory (never dest.parent); Pillow frombytes grid, PNG saved with no info -> metadata-free by construction
def adobe_marker(info: VideoInfo) -> bool                 # any ADOBE_MARKERS substring in tags
def load_reel_record(root: Path, reel_sha256: str) -> dict | None  # None if absent; VideoError if a clip is outside root,
    # a symlink, not VID_EXT, hash-changed, or reel_sha256 mismatches
```
Reel record JSON (`runs/reels/<sha>.json`, written by C, read by A, embedded as `critic.asset.reel`; paths root-relative):
```json
{"version": 1, "reel_sha256": "<64hex>", "fps": 30, "size": [1080, 1920], "duration_s": 24.0,
 "clips": [{"path": "sources/demo/a.mp4", "sha256": "<64hex>"}],
 "shots": [{"clip": 0, "in_s": 1.0, "out_s": 5.5}],
 "captions": [{"start_s": 0.5, "end_s": 3.0, "text": "..."}],
 "cards": [{"path": "runs/demo/p/cards/title.png", "sha256": "<64hex>", "kind": "title", "start_s": 0, "end_s": 2}],
 "audio": {"path": "sources/demo/bed.m4a", "sha256": "<64hex>"} | null}
```
### render.py (C): D1 shot list, D2 captions, D3 cards, optional audio
```python
@dataclass(frozen=True) class Shot: clip: Path; in_s: float; out_s: float
@dataclass(frozen=True) class Caption: start_s: float; end_s: float; text: str
@dataclass(frozen=True) class Card: png: Path; start_s: float; end_s: float; kind: str
def build_reel_cmd(shots, overlays: list[tuple[Path, float, float]], out: Path, audio: Path | None) -> list[str]  # pure; tested
def render_reel(root: Path, shots: list[Shot], out: Path, captions: tuple[Caption, ...] = (),
                cards: tuple[Card, ...] = (), audio: Path | None = None) -> Path   # writes the mp4, then the reel record
```
- Shots: `-ss in_s -t (out_s-in_s) -f mov -i clip`, each scaled and cropped to 1080x1920 at 30 fps, then concat. Checks: clip in VID_EXT,
  inside root, 0 <= in_s < out_s, out_s - in_s >= SHOT_MIN_S, out_s <= probe(clip).duration_s, total <= REEL_MAX_S.
- Captions: Pillow draws each one onto a transparent 1080x1920 PNG in a private TemporaryDirectory with a fixed name (`cap-{i}.png`).
  Font: `ImageFont.load_default(size=CAPTION_SIZE)` (Pillow's bundled font, as render_post uses; DejaVu as fallback; no Adobe Fonts), wrapped with `_wrap`. Caption text never enters argv or the filter graph,
  so drawtext escaping is not needed. Refuse text over CAPTION_MAX_CHARS or with Cc/Cf characters, and windows outside [0, total].
- Cards: the PNG must be inside root, exactly 1080x1920, and opened by Pillow. It is re-encoded to `card-{i}.png` in the tmp dir, so
  metadata is dropped and the name holds no `%` for image2. Kind must be in CARD_KINDS. Overlays use
  `overlay=enable='between(t,{a:.3f},{b:.3f})'`, with numbers only in the graph.
- Audio: absent gives `-an` (silent default). When given: inside root, suffix in AUDIO_DEMUXER, forced `-f`,
  `-map {n}:a:0 -c:a aac -t total`.
- Every ffmpeg call: `FFMPEG_SAFE`-style input flags, `timeout=RENDER_TIMEOUT_S`, `env=FFMPEG_ENV`.
- Registry `render.reel` schema (replaces clips/seconds_each): `{"shots": [{"clip": PATH, "in_s": num>=0, "out_s": num>0}] (1..REEL_MAX_SHOTS),
  "out": PATH, "captions"?: [{"start_s", "end_s", "text": str<=120}], "cards"?: [{"png": PATH, "start_s", "end_s", "kind": enum}],
  "audio"?: PATH}`, with additionalProperties false at every level. Paths go through `_p`, and `out` through `_out` (runs/ only).
### critic.py (A; stays < 300 lines)
- `RULES += ("duration", "fps", "audio", "adobe_marker")`; `BLOCK_ONLY = {"consent", "adobe_marker"}` (Q3: people and
  security block-only; duration, fps and audio are format/brand rules, so log is allowed). Aspect: no new rule. `size` already
  requires exactly 1080x1920 for `reel`.
- Profile key (optional; absent sub-key = check skipped): `"video": {"duration_s": [15, 90], "fps": [24, 60], "audio": "required"|"forbidden"|"any"}`.
  If `duration_s` is absent and the format is `reel`, use REEL_DURATION_S (D4; profile_hash unchanged).
  `_check_video_profile(v: object) -> None` is called from `rule_modes` (ValueError at the boundary: lo <= hi, numbers, audio enum).
- `check_video(info: VideoInfo, rules: dict) -> list[tuple[str, str]]`. `check_size` uses `probe` (today's ffprobe call has no timeout and no forced demuxer).
  For VID_EXT, `_raw_findings` runs size, video, adobe_marker, then `check_palette`/`check_tone` on a contact sheet in a TemporaryDirectory.
  Delete the "video tone/palette checks skipped" ponytail line.
### judge.py (B; stays < 320 lines)
- `VIDEO_SUFFIXES = tuple(sorted(critic.VID_EXT)); STAGE2_SUFFIXES = IMAGE_SUFFIXES + VIDEO_SUFFIXES`; `_validate` accepts both.
- `build_prompt(task, profile, text, image_file, original_name, sheet: Sheet | None = None) -> str`. Sheet line: "Read the image
  file asset.png in the current directory: a contact sheet of {n} frames from a 9:16 Reel, left to right, top to bottom, at
  {ts} seconds. Judge the Reel from these frames and the copy." ts are host floats.
- `run_stage2` (signature unchanged): for video, `contact_sheet(image, work / SHEET_NAME)` replaces `_clean_copy`. The MP4 is
  never copied into `work`. Same `_sample`/`_aggregate` (k=3, Q4). Verdict gains
  `"media": {"kind": "contact_sheet", "file": "asset.png", "frames": 6, "timestamps_s": [1.25, ...], "sheet_sha256": "<64hex>"}`.
### bridge/critique.py (B)
- Gate uses `judge.STAGE2_SUFFIXES` (fixes "image type .mp4 not accepted by stage 2").
- `_asset_ref`: for VID_EXT adds `"reel": load_reel_record(root, sha)` when present. Caption texts from the record are
  joined into `text` for stage 1 `banned_facts` and stage 2 copy. `critic.asset.sha256` stays the MP4's sha256.
- Any clip whose `probe` shows `adobe_marker`: `route_human(root, task, "source clip carries an Adobe encoder tag", critic=...)`, before stage 2.
### studio/c2pa_sign.py (B; < 240 lines)
- `MIME[".mp4"] = "video/mp4"` (.mov unverified: refused with SignRefused until a probe passes).
- `manifest_for_reel(reel: dict, record: dict, title: str) -> dict`: actions shape A (fact 3), with one `placed` per unique clip
  and per card. The edited description is numbers only (`"24 s from 6 shots of 4 clips, 5 captions, 3 cards, 1080x1920, 30 fps"`).
  Audio is hashed in the passport and is not an ingredient (audio MIME unverified; ponytail, add after a probe). `STEP_LABEL` holds the same numbers,
  plus `_approval(record)`.
- `sign_reel(asset: Path, clips: list[Path], cards: list[Path], reel: dict, record: dict, keys: SigningKeys, dest: Path) -> dict`:
  ingredient titles `clip-{i}{suffix}` / `card-{i}.png` (never source filenames), relationship `componentOf`, thumbnails off; same atomic write via an
  extracted `_write_atomic(data: bytes, dest: Path) -> None`; returns `read_back(dest)`.
### studio/passport.py (C)
When `rec["asset"].get("reel")`: re-hash each clip, card and audio inside root (refuse change or symlink: PassportRefused). Build
`contact_sheet.png` from the bundle's asset copy unless Adobe-touched. Sign with `sign_reel`, or skip with `adobe_touched` /
`no clip record`. No replica copy. passport.json adds:
`"reel": {"clips": [...], "shots": [...], "cards": [...], "audio": {...} | null, "captions": <count>, "fps": 30,
"contact_sheet": {"file": "contact_sheet.png", "sha256": "...", "timestamps_s": [...]} | null}`, `digital_source_type` = compositeCapture.

## Named tests (real ffmpeg on lavfi clips from tests/video_fixtures.py; real c2pa; fake only claude/codex bins)
- tests/test_video_frames.py::test_probe_reads_duration_fps_audio_and_rotation
- tests/test_video_frames.py::test_contact_sheet_is_full_grid_png_without_metadata
- tests/test_video_frames.py::test_hls_playlist_named_mp4_refused (m3u8 text pointing at a file outside root: VideoError)
- tests/test_video_frames.py::test_reel_record_refuses_clip_outside_root_or_changed
- tests/test_video_frames.py::test_load_reel_record_refuses_sha_mismatch_and_changed_card
- tests/test_critic.py::test_reel_duration_out_of_bounds_fails (and the 15-90 s default when the profile is silent)
- tests/test_critic.py::test_reel_fps_out_of_bounds_fails
- tests/test_critic.py::test_reel_audio_required_without_stream_fails
- tests/test_critic.py::test_off_palette_reel_fails_on_sampled_frames
- tests/test_critic.py::test_video_rules_in_log_mode_attach_without_failing
- tests/test_critic.py::test_adobe_marker_is_block_only_and_fires_on_encoder_tag
- tests/test_critic.py::test_bad_video_profile_refused
- tests/test_judge.py::test_reel_judge_workdir_holds_only_contact_sheet (fake claude lists cwd)
- tests/test_judge.py::test_reel_verdict_records_contact_sheet_frames_and_timestamps
- tests/test_judge.py::test_mp4_title_tag_injection_never_reaches_prompt
- tests/test_judge.py::test_adobe_touched_reel_refused_by_stage2
- tests/test_critique.py::test_reel_reaches_stage2_not_human (regression: dry-run bug)
- tests/test_critique.py::test_reel_asset_sha_is_mp4_and_carries_clip_record
- tests/test_critique.py::test_adobe_touched_reel_never_calls_judge
- tests/test_critique.py::test_clip_with_adobe_encoder_tag_routes_human
- tests/test_critique.py::test_banned_fact_in_burned_caption_fails_stage1
- tests/test_c2pa_sign.py::test_sign_reel_round_trip_valid_with_clip_ingredients
- tests/test_c2pa_sign.py::test_reel_manifest_holds_no_clip_filenames (clip named with INJECTION)
- tests/test_c2pa_sign.py::test_mov_reel_refused
- tests/test_c2pa_sign.py::test_reel_card_signed_as_png_ingredient
- tests/test_passport.py::test_reel_bundle_has_reel_sheet_and_clip_hashes
- tests/test_passport.py::test_reel_bundle_refuses_changed_clip
- tests/test_passport.py::test_adobe_touched_reel_unsigned_without_sheet
- tests/test_passport.py::test_reel_without_clip_record_skips_signing
- tests/test_render.py::test_reel_shot_list_duration_is_sum_of_shots (replaces the old seconds_each call; intended change)
- tests/test_render.py::test_caption_with_filtergraph_syntax_never_in_argv (text `x';[0:v]movie=/etc/passwd` renders; argv lacks it)
- tests/test_render.py::test_card_visible_only_inside_its_window (pixel colour at t inside vs outside)
- tests/test_render.py::test_card_outside_root_or_wrong_size_refused
- tests/test_render.py::test_shot_bounds_refused (out<=in, past clip end, total over REEL_MAX_S)
- tests/test_render.py::test_reel_silent_by_default_and_has_audio_when_given
- tests/test_render.py::test_reel_writes_record_with_clip_card_caption_hashes

## Hooks
1. Seal and passport seal hook: entry points unchanged. `asset.reel` rides in the chain record. `_check_asset` re-hashes the MP4.
2. Builder C, docs: GUIDE.md render row adds `runs/reels/`; roles/asset-editor.md: render.reel takes shots/captions/cards/audio.
3. Calibration and redteam: no change. `fixtures/profile_digital.json` stays untouched (the D4 default lives in code).
4. Package 8 checks D1-D5 at its start. This plan delivers D1-D3 (C), D4 (A + B) and D5 (B).

## Security notes
1. STUDIO_ROLE bypass: no new op. Frames and sheets are reachable only via `critique.run` (still no `judge.stage2` op).
   `render.reel` stays kind `edit`. `approve-asset` and `passport --rebuild` stay owner-only. The reel record is written by the host op.
   ponytail: a pane with direct FS access could forge `runs/reels/*.json` and mislabel ingredients. The owner's seal
   approval and the clip re-hash bound it. Upgrade: re-render from the clips in a tmp dir and compare sha.
2. Key exposure: ffmpeg, ffprobe and c2pa run host-side only, never in bwrap. Their env is `FFMPEG_ENV` (no ANTHROPIC/OPENAI
   keys). Signing keys load lazily in `passport._sign` as today. The judge env rule is unchanged.
3. Path escapes: reel, clips, cards and audio pass `_p` (registry) and are re-checked inside root after `resolve()` in critique, the reel record
   and the passport. Refuse symlinks and non-VID_EXT. Paths are absolute so nothing parses as an option. `-f mov` plus
   `-protocol_whitelist file` blocks HLS/concat playlists that would read other files or URLs into frames.
4. Injection: caption text reaches pixels only through Pillow. No drawtext, and the filter graph holds only numbers and
   fixed tmp names, so filter-graph injection has no path. Judge: the workdir holds only the Pillow-built sheet. MP4 tags, clip names and the reel record never enter the
   prompt. Only `original_filename` goes inside the existing escaped data block. Timestamps are host floats.
5. Adobe-touched leaks (conflict 5, 6.16): adobe_touched routes to human before any sheet is built for the judge. The passport
   builds no sheet and does not sign. The stage 1 sheet is a temp file, deleted, never logged (same as stage 1 on Adobe images
   today). Encoder-tag detection (`adobe_marker`, block-only) catches Premiere/AME exports the author forgot to flag.
   ffmpeg concat drops source tags, so clips are probed too. 17(B): the passport holds hashes, numbers and our verdicts only.

## Owner questions (defaults apply until answered)
1. Reel C2PA action shape and source type. Default A: `created` with `compositeCapture` + `placed` per clip and card, because a cut
   with burned captions is a composite. The D5 wording in video-demo-plan.md says `digitalCapture`. Alt: `digitalCapture`, or
   B (Q15-style `opened` on clip 0). P8 should accept either as "D5 met".
2. Audio. Default silent. An owned track is used only when the task passes `audio` (matches video-demo-plan owner Q2).
