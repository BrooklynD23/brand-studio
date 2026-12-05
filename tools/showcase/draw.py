"""Shared drawing helpers, run data and the hierarchy replay scene for the showcase."""
import sys
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import timeline as tl

ROOT = Path(__file__).resolve().parents[2]
PKG = "demo-20261204"
RUN = ROOT / "runs/demo" / PKG
PASSPORT = ROOT / "runs/passport/T-105"
STEPS = tl.load_steps(ROOT / "runs/studio/steps.jsonl")
MUSIC = (Path("/tmp/claude-1000/s/527313641861/scratchpad/dl-music/src.wav"),
         ROOT / "fixtures/audio/hidrosfera_60s.m4a")
W, H, FPS, FADE = 1920, 1080, 30, 0.35
BG, PANEL, LINE, INK, MUTED, DIM = "#161617", "#1d1d1f", "#424245", "#f5f5f7", "#a1a1a6", "#6e6e73"
RED, BLUE, PURPLE, GREEN = "#d8412f", "#60c2ff", "#b28fef", "#68d7a1"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
CREDIT = "Music: Hidrosfera by Lebrozu, CC0 (Wikimedia Commons)"
BLACK = Image.new("RGB", (W, H), "#000000")


@lru_cache(None)
def font(size, mono=False, bold=False):
    name = "DejaVuSans" + ("Mono" if mono else "") + ("-Bold" if bold else "")
    return ImageFont.truetype(str(FONT_DIR / f"{name}.ttf"), size)


def canvas():
    img = Image.new("RGB", (W, H), BG)
    return img, ImageDraw.Draw(img)


def put(d, xy, s, size=26, fill=INK, mono=False, bold=False, anchor="la"):
    d.text(xy, s, font=font(size, mono, bold), fill=fill, anchor=anchor)


def wrap(s, size, width, mono=False):
    f, lines, cur = font(size, mono), [], ""
    for word in s.split():
        nxt = f"{cur} {word}".strip()
        if cur and f.getlength(nxt) > width:
            lines, cur = lines + [cur], word
        else:
            cur = nxt
    return lines + ([cur] if cur else [])


def clip(s, size, width, mono=True):
    f = font(size, mono)
    while f.getlength(s) > width:
        s = s[:-2] + "…"
    return s


def panel(d, box, title=None, accent=BLUE):
    d.rounded_rectangle(box, 14, fill=PANEL, outline=LINE, width=2)
    if title:
        put(d, (box[0] + 24, box[1] + 18), title, 24, accent, bold=True)


def rel(p):
    """Repo-relative text for a path: never an absolute path, home or user name on screen."""
    p, root = str(p), str(ROOT) + "/"
    return p[len(root):] if p.startswith(root) else (Path(p).name if p.startswith(("/", "~")) else p)


def ease(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def step(kind=None, effect=None, op=None, ok=None):
    return [s for s in STEPS if (kind is None or s["kind"] == kind) and (effect is None or s.get("effect") == effect)
            and (op is None or s.get("op") == op) and (ok is None or s.get("ok") == ok)]


# ---- 3 hierarchy timeline ------------------------------------------------------------------------
NODES = {"owner": (600, 140, INK), "demo": (600, 255, GREEN), "studio-lead": (600, 370, RED),
         "script-generator": (250, 485, BLUE), "brand": (950, 485, PURPLE), "copywriter": (250, 600, GREEN),
         "director": (600, 600, BLUE), "asset-editor": (600, 715, PURPLE), "brand-critic": (600, 830, RED),
         "seal": (600, 945, GREEN)}
LABEL = {"demo": "demo runner", "seal": "owner seal"}
EDGES = [("owner", "demo"), ("demo", "studio-lead"), ("studio-lead", "script-generator"), ("studio-lead", "brand"),
         ("script-generator", "copywriter"), ("script-generator", "director"), ("director", "asset-editor"),
         ("copywriter", "asset-editor"), ("asset-editor", "brand-critic"), ("brand-critic", "seal")]
NW, NH = 280, 78


def node_spans():
    def ts(s):
        return s["t"].timestamp()
    spans = {r: [] for r in NODES}
    for role, task_id, a, b in tl.role_spans(STEPS):
        spans[role].append((a.timestamp(), b.timestamp(), task_id))
    seed, stop, seal = step("demo", "seed")[0], step("demo", "stop")[0], step("seal")[0]
    spans["owner"] += [(ts(seed), ts(seed), ""), (ts(stop), ts(seal), "")]
    spans["demo"] += [(ts(s), ts(s), "") for s in step("demo")]
    spans["seal"].append((ts(seal), 4e9, ""))
    return spans


def replay_map():
    """Video seconds -> real epoch seconds: start-up, work, idle gap (cut), resumed tail."""
    seed, nudge = step("demo", "seed")[0]["t"].timestamp(), step("demo", "nudge")[0]["t"].timestamp()
    seal = step("seal")[0]["t"].timestamp()
    pairs = list(pairwise(STEPS))
    a, b = max(pairs, key=lambda p: (p[1]["t"] - p[0]["t"]).total_seconds() if p[0]["kind"] != "setting" else 0)
    g0, g1 = a["t"].timestamp(), b["t"].timestamp()
    segs = [(6, seed - 3, nudge - 4), (44, nudge - 4, g0 + 3), (3, g0 + 3, g1 - 5), (7, g1 - 5, seal + 4)]
    return segs, tl.time_map(segs), (a, b)


SPANS = node_spans()
SEGS3, REAL_AT, GAP = replay_map()


def glow_level(role, t):
    hits = 0
    for k in range(6):
        r0, r1 = REAL_AT(max(t - 0.1 * k - 0.5, 0)), REAL_AT(max(t - 0.1 * k, 0))
        hits += any(a <= r1 and b >= r0 for a, b, _ in SPANS[role])
    return hits / 6


@lru_cache(None)
def halo(color):
    im = Image.new("RGBA", (NW + 80, NH + 80), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((40, 40, NW + 40, NH + 40), 16, fill=color)
    return im.filter(ImageFilter.GaussianBlur(16))


def draw_edges(img, d, levels):
    for a, b in EDGES:
        (ax, ay, _), (bx, by, c) = NODES[a], NODES[b]
        col = c if levels[b] > 0.5 else LINE
        my = (ay + NH // 2 + by - NH // 2) // 2
        d.line([(ax, ay + NH // 2), (ax, my), (bx, my), (bx, by - NH // 2)], fill=col, width=3)
    bx, by, _ = NODES["brand"]
    ex, ey, c = NODES["asset-editor"]
    col = c if levels["asset-editor"] > 0.5 else LINE
    d.line([(bx, by + NH // 2), (bx, ey), (ex + NW // 2, ey)], fill=col, width=3)


def last_op(role, real):
    """Latest op this role ran inside its current span, else the nudged task."""
    started = [(a, task) for a, _, task in SPANS[role] if a <= real]
    if not started:
        return ""
    a, task = started[-1]
    ops = [s for s in STEPS if s["kind"] == "op" and s["role"] == role and a <= s["t"].timestamp() <= real]
    return f"{ops[-1].get('task_id') or ''} {ops[-1]['op']}".strip() if ops else f"{task} nudged"


def draw_nodes(img, d, levels, real):
    for role, (x, y, c) in NODES.items():
        lv = levels[role]
        if lv > 0:
            h = halo(c)
            mask = h.getchannel("A").point(lambda v, lv=lv: int(v * lv * 0.8))
            img.paste(h, (x - NW // 2 - 40, y - NH // 2 - 40), mask)
        box = (x - NW // 2, y - NH // 2, x + NW // 2, y + NH // 2)
        d.rounded_rectangle(box, 14, fill=PANEL if lv > 0.3 else BG, outline=c if lv > 0.3 else LINE, width=3)
        name_col = INK if lv > 0.3 else DIM
        if lv > 0.3 and role in tl.ROLES:
            put(d, (x, y - 14), LABEL.get(role, role), 24, name_col, bold=True, anchor="mm")
            put(d, (x, y + 18), clip(last_op(role, real), 22, NW - 24), 22, c, mono=True, anchor="mm")
        else:
            put(d, (x, y), LABEL.get(role, role), 24, name_col, bold=True, anchor="mm")


def draw_feed(d, real, t_new):
    rows = [(s, tl.feed_line(s)) for s in STEPS if s["t"].timestamp() <= real and tl.feed_line(s)]
    panel(d, (1180, 170, 1880, 700), "step log  runs/studio/steps.jsonl", BLUE)
    for i, (s, (hms, who, what, mark)) in enumerate(rows[-11:]):
        y = 225 + i * 42
        fresh = s is rows[-1][0]
        col = RED if mark == "FAIL" else (MUTED if who == "demo" else (INK if fresh else MUTED))
        if fresh:
            d.rectangle((1186, y - 4, 1191, y + 28), fill=BLUE)
        put(d, (1204, y), hms, 22, DIM, mono=True)
        put(d, (1328, y), clip(who, 22, 180, False), 22, col)
        put(d, (1515, y), clip(what, 22, 300 if mark else 340, False), 22, col)
        put(d, (1862, y), mark, 22, RED if mark == "FAIL" else GREEN, anchor="ra")


def draw_side(d, real, t):
    seg = next(i for i, s in enumerate(SEGS3) if t <= sum(x[0] for x in SEGS3[:i + 1]))
    dur, a, b = SEGS3[seg]
    clock = step()[0]["t"].fromtimestamp(real, step()[0]["t"].tzinfo)
    panel(d, (1180, 40, 1880, 150))
    put(d, (1204, 58), clock.strftime("%H:%M:%S"), 52, INK, mono=True, bold=True)
    put(d, (1860, 66), clock.strftime("%Y-%m-%d  UTC%z"), 22, MUTED, anchor="ra")
    put(d, (1860, 104), f"replay x{round((b - a) / dur)}", 22, BLUE, anchor="ra")
    draw_feed(d, real, t)
    panel(d, (1180, 720, 1880, 880), "task folders", GREEN)
    counts = tl.folder_counts(STEPS, clock)
    for i, k in enumerate(tl.FOLDERS):
        x = 1204 + i * 134
        put(d, (x, 770), k, 22, MUTED)
        put(d, (x, 802), str(counts[k]), 44, GREEN if k == "approved" and counts[k] else INK, bold=True)
    put(d, (1180, 910), "A node glows from its nudge until its task's", 22, DIM)
    put(d, (1180, 942), "tasks.finish / critique.run; idle nodes dim.", 22, DIM)


def seg_hierarchy(t):
    img, d = canvas()
    real = REAL_AT(t)
    put(d, (40, 40), "who did what, replayed from the step log", 26, MUTED)
    levels = {r: glow_level(r, t) for r in NODES}
    draw_edges(img, d, levels)
    draw_nodes(img, d, levels, real)
    draw_side(d, real, t)
    g_start = SEGS3[0][0] + SEGS3[1][0]
    if g_start - 0.3 <= t <= g_start + SEGS3[2][0] + 0.3:
        a, b = GAP
        d.rounded_rectangle((120, 420, 1080, 660), 18, fill=BG, outline=BLUE, width=3)
        put(d, (600, 470), f"idle {a['time'][11:19]} → {b['time'][11:19]}  (cut)", 30, INK, bold=True, anchor="mm")
        put(d, (600, 530), clip(a.get("error") or "", 22, 900, False), 22, RED, anchor="mm")
        put(d, (600, 600), f"runner resumed: {b['effect']} {b['role']} {b['task_id']}", 26, BLUE, anchor="mm")
    return img
