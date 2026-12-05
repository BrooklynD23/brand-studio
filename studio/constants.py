"""Every studio limit and fixed value, in one place."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_S = 60
MAX_CALLS = 200
MAX_MSG_BYTES = 1_000_000
MAX_LOG_LINES = 1000
RUNS_REL = Path("runs")
AUDIT_REL = Path("runs") / "studio" / "audit.jsonl"
REPLICA_REL = Path("runs") / "replica"
CHILD = Path(__file__).with_name("child.py")
CHILD_IN_SANDBOX = "/studio/child.py"
BWRAP = "bwrap"
# Only /usr (python + stdlib) is visible: no home, no project, no /mnt.
BWRAP_ARGS = ("--unshare-all", "--die-with-parent", "--new-session",
              "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--symlink", "usr/bin", "/bin", "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp")
CHILD_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}  # no host env: keys stay in the host
EXIT_CODES = {"completed": 0, "paused": 3, "error": 1}

# WP2 step log (week 3). One file for every package, with a pkg field (owner decision D3, 2026-11-23).
STUDIO_REL = Path("runs") / "studio"
STEPS_REL = STUDIO_REL / "steps.jsonl"
CODE_REL = STUDIO_REL / "code"  # <sha256>.py, written before the child starts
ROOT_ENV = "STUDIO_ROOT"  # steplog default root when the caller passes none (tests, page)
ROLE_ENV = "STUDIO_ROLE"  # set per pane by team/launch.sh; an agent could change it (D4, until per-pane tokens)
PKG_ENV = "STUDIO_PKG"
# Recording scope (17(B), 5a 6, EVAL-PLAN week 3 trace fields): our own protocol fields only. Never full prompts,
# image bytes or UI content; args are validated op inputs with long strings cut and secrets redacted.
STEP_KEYS = frozenset({
    "seq", "time", "kind", "run_sha", "role", "pkg", "task_id", "round", "op", "args", "target", "effect",
    "model", "cost_usd", "decision", "status", "ok", "ms", "out_sha256", "error", "actor", "note"})
STEP_KINDS = frozenset({"op", "setting", "control", "human_edit", "revert", "seal", "memory", "demo"})  # demo: P8 runner
STEP_STATUSES = frozenset({"ok", "error", "paused", "refused"})
DECISIONS = frozenset({"allow", "ask", "deny"})
STEP_STR_MAX = 200  # longer strings in a step are cut
STEP_LIST_MAX = 20  # longer lists in step args are cut
STEP_DEPTH_MAX = 4  # deeper structures in step args become "[...]"
SECRET_NAME = r"(?i)(key|token|secret|passw|auth|cookie|credential)"  # dict keys whose values are never logged
SECRET_VALUE = (r"sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}"
                r"|(?i:(api[_-]?key|token|secret|password)\s*[:=]\s*\S+)")
REDACTED = "[redacted]"
FOLLOW_POLL_S = 0.5
TASK_DIRS = ("claimed", "done", "inbox", "passed", "human", "approved", "rejected")  # where a step looks up a task's pkg and round

# Package 2 approval seal: owner approve/reject, one record per task (final), hash-linked chain.
SEALS_REL = STUDIO_REL / "seals.jsonl"  # the chain; flock target
APPROVED_REL = Path("tasks") / "approved"
REJECTED_REL = Path("tasks") / "rejected"
SEALABLE_DIRS = ("passed", "human")
SEAL_DECISIONS = ("approved", "rejected")
SEAL_SOURCES = ("cli", "page", "cockpit")
SEAL_GENESIS = "0" * 64  # prev of the first record
SEAL_REASON_MAX = 500
TASK_ID_RE = r"^T-[0-9]{3,}(-r[23])?$"  # same as bridge/task_schema.json id
SESSION_RE = r"^[a-z0-9][a-z0-9_-]{0,47}$"  # same as studio/registry.py SESSION

# Package 3 Edit Passport + C2PA (passport-plan.md). Keys live under the owner's home, never in the repo or sandbox.
PASSPORT_REL = RUNS_REL / "passport"  # runs/passport/<task_id>/
BUNDLE_FILE_MODE, BUNDLE_DIR_MODE = 0o644, 0o755  # a bundle is meant to be shared; keys stay 0600 elsewhere
KEYS_DIR_PARTS = (".brand-studio", "keys")  # under Path.home(), resolved at call time (tests set HOME)
KEY_FILE, CHAIN_FILE = "signer.key", "chain.pem"  # PKCS8 EC P-256 key; leaf PEM + CA PEM
KEYS_DIR_MODE, KEY_FILE_MODE = 0o700, 0o600
CERT_DAYS = 365
C2PA_ALG = b"es256"
C2PA_SETTINGS = {"builder": {"thumbnail": {"enabled": False}}}
C2PA_CLAIM_GENERATOR = {"name": "brand-studio", "version": "0.3"}
APPROVAL_LABEL = "org.brand-studio.approval"
STEP_LABEL = "org.brand-studio.step"  # key inside action parameters
IPTC = "http://cv.iptc.org/newscodes/digitalsourcetype/"
SOURCE_CAPTURE = IPTC + "digitalCapture"
GENERATIVE_SOURCE = {"gen.create": IPTC + "trainedAlgorithmicMedia",  # placeholder: no gen op exists yet
                     "gen.fill": IPTC + "compositeWithTrainedAlgorithmicMedia"}
C2PA_ACTION = {"crop": "c2pa.cropped"}  # every other replica OP_RANGES op -> "c2pa.edited"

# Package 6 judge calibration card (calibration-plan.md). Owner labels live under the eval home, never in the repo.
CALIB_REL = RUNS_REL / "calibration"  # runs/calibration/<card_id>/card.{json,md}: aggregates only
EVAL_HOME_ENV = "BRAND_STUDIO_EVAL_HOME"  # tests point it at tmp; default Path.home() / EVAL_HOME_DEFAULT
EVAL_HOME_DEFAULT = ".brand-studio-eval"
CALIB_PROFILE_REL = Path("fixtures") / "profile_digital.json"  # default --profile, relative to the root
CALIB_K = 5  # raw samples per judge per item (EVAL-PLAN 4)
CALIB_MAJORITY = 3  # judge label = 3 of 5 valid samples
CALIB_BUDGET_USD = 40.0  # guess: 60 items x 5 x ~$0.13; stop and mark the card "stopped: budget"
KAPPA_BAR, KAPPA_LOWER_BAR, FLIP_BAR = 0.6, 0.4, 0.10
CODEX_NO_KEY = "not run: no OPENAI_API_KEY"
CALIB_NOT_RUN_BUDGET = "not run: budget"
CALIB_STOPPED = "stopped: budget"
CODEX_LOGIN_TIMEOUT_S = 60
CARD_ID_RE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9a-f]{8}"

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
PROPOSALS_FILE = "proposals.jsonl"  # under memory.memory_dir(); plan layout

# Package 7 video support (video-support-plan.md). ffmpeg/ffprobe run host-side only, never in bwrap.
FFPROBE_TIMEOUT_S = 30
FFMPEG_FRAME_TIMEOUT_S = 60
RENDER_TIMEOUT_S = 600
FFMPEG_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}  # no host keys reach ffmpeg/ffprobe
FFMPEG_SAFE = ("-nostdin", "-protocol_whitelist", "file", "-f", "mov")  # mov demuxer reads mp4+mov; refuses HLS/concat
FFPROBE_SAFE = FFMPEG_SAFE[1:]  # ffprobe has no -nostdin; callers pass stdin=DEVNULL
VID_EXT = frozenset({".mp4", ".mov"})
SHEET_FRAMES = 6
SHEET_COLS = 3
SHEET_TILE = (270, 480)  # full grid: no padding pixels skew palette shares
SHEET_NAME = "asset.png"  # fixed name in the judge workdir
REEL_REC_REL = RUNS_REL / "reels"  # runs/reels/<reel_sha256>.json, written by the host op
REEL_SHA_RE = r"^[0-9a-f]{64}$"
ADOBE_MARKERS = ("adobe", "premiere", "after effects", "media encoder")
SOURCE_COMPOSITE_CAPTURE = IPTC + "compositeCapture"
REEL_INGREDIENT = "clip-{i}"
CARD_INGREDIENT = "card-{i}"
REEL_DURATION_S = (15, 90)  # D4: reel default when the profile sets no video.duration_s
REEL_MAX_SHOTS = 30
REEL_MAX_CAPTIONS = 40
REEL_MAX_CARDS = 10
REEL_MAX_S = 180
SHOT_MIN_S = 0.5
CAPTION_MAX_CHARS = 120
CAPTION_SIZE = 56
CARD_KINDS = ("title", "end", "lower_third")
AUDIO_DEMUXER = {".m4a": "mov", ".mp3": "mp3", ".wav": "wav"}  # forced -f per suffix, same playlist guard
VIDEO_AUDIO_MODES = ("required", "forbidden", "any")  # profile video.audio
REEL_OUT_SUFFIX = ".mp4"  # render.reel output; .mov clips are inputs only
REEL_PRESET = "veryfast"
CAPTION_BOTTOM = 360  # px above the frame bottom: clear of the Reels UI
CAPTION_TAGS = ("Cc", "Cf")  # control and format chars (NUL, RTL override, zero-width) are refused
REEL_SHEET_FILE = "contact_sheet.png"  # in the passport bundle
RESULT_ASSET_KEYS = ("reel", "image")  # critique.run with no image/text judges the stored task result's asset
REEL_KEY_FILE = "reel_hmac.key"  # under KEYS_DIR_PARTS: host-only HMAC key for runs/reels records
REEL_KEY_BYTES = 32
REEL_HMAC_FIELD = "hmac"

# Package 8 demo runner (video-demo-plan.md sections 6-8, 16). Owner-only, foreground; never seals, never sends keys.
DEMO_PKG_RE = r"^demo-[0-9]{8}(-[a-z0-9]+)?$"
DEMO_SEED_ID = "T-100"
DEMO_BRIEF_REL = Path("fixtures") / "brief_digital_reel.json"
DEMO_PROFILE_REL = "fixtures/profile_digital.json"
DEMO_CLIPS_REL = Path("sources/demo")  # P8-A demo_clips: footage, inventory, rights
DEMO_INVENTORY_FILE = "inventory.json"
DEMO_RIGHTS_FILE = "rights.csv"
DEMO_SIZE = (1080, 1920)
DEMO_FPS = 30
DEMO_AUDIO_REL = "fixtures/audio/hidrosfera_60s.m4a"  # owner answer 2 (CC0)
DEMO_AUDIO_LICENSE_REL = "fixtures/audio/LICENSE.md"
DEMO_RIGHTS_FIELDS = ("path", "owner", "license", "source", "people")
DEMO_FFMPEG_TIMEOUT_S = 120
DEMO_OUT_REL = RUNS_REL / "demo"  # runs/demo/<pkg>/
DEMO_PATH_PREFIXES = ("sources/demo/", "runs/demo/", "tasks/", "fixtures/")  # every input path must sit under one
DEMO_PATH_KEYS = ("brief", "profile", "audio", "plan", "inventory", "out", "clips", "cards")  # inputs keys holding paths
DEMO_ROSTER = ("studio-lead", "script-generator", "brand", "copywriter", "director", "asset-editor", "brand-critic")
DEMO_REEL_ROLE = "asset-editor"  # its finished task gets the critic nudge
DEMO_CRITIC_ROLE = "brand-critic"
DEMO_PROTECTED_PANE = "{ws}:p1"  # the owner's pane in the herd workspace: the runner prints the line, never prompts it
DEMO_PROMPTABLE = ("idle", "done")  # herdr states that are not mid-turn; working/blocked/unknown wait
DEMO_POLL_S = 5.0
DEMO_STUCK_MIN = 10.0  # one re-nudge after this, then Outcome stuck
DEMO_MAX_MIN = 40.0
DEMO_PROMPT_TIMEOUT_MS = 15000
# Prompts carry the task id only, never task fields (injection, plan section 8).
DEMO_NUDGE = "Task {task_id} in tasks/inbox is for you. Follow your role file and docs/agents/GUIDE.md."
DEMO_CRITIC_NUDGE = f'Run critique.run(task_id="{{task_id}}", profile="{DEMO_PROFILE_REL}").'
DEMO_EXIT = {"awaiting_seal": 0, "dry_run": 0, "human": 3, "stuck": 3, "budget": 3, "timeout": 3, "aborted": 3,
             "refused": 2}
DEMO_BRIEF_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["brand", "format", "goal", "duration_s", "must_say", "must_not", "cta"],
    "properties": {
        "brand": {"const": "DIGITAL"}, "format": {"const": "reel"},
        "goal": {"type": "string", "minLength": 1, "maxLength": 280},
        "duration_s": {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 90},
                       "minItems": 2, "maxItems": 2},
        "must_say": {"type": "array", "items": {"type": "string", "maxLength": 120}, "maxItems": 20},
        "must_not": {"type": "array", "items": {"type": "string", "maxLength": 120}, "maxItems": 20},
        "cta": {"type": "string", "minLength": 1, "maxLength": 120},
        "audio": {"type": "string", "pattern": r"^fixtures/audio/[A-Za-z0-9_.-]+\.(m4a|mp3|wav)$"},
    },
}
