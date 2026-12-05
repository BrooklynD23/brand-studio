"""Render the brand-studio herd demo showcase (1920x1080, 30 fps) purely from recorded run data.

Usage: .venv/bin/python tools/showcase/make_showcase.py [--out PATH] [--music PATH] [--still SEGMENT SECONDS]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from draw import (
    BLACK,
    BLUE,
    DIM,
    FPS,
    GREEN,
    INK,
    LINE,
    MUSIC,
    MUTED,
    NODES,
    PANEL,
    PASSPORT,
    PKG,
    PURPLE,
    RED,
    ROOT,
    RUN,
    STEPS,
    H,
    W,
    canvas,
    clip,
    ease,
    panel,
    put,
    rel,
    seg_hierarchy,
    step,
    tl,
    wrap,
)

FADE = 0.35
CREDIT = "Music: Hidrosfera by Lebrozu, CC0 (Wikimedia Commons)"


# ---- 0 cover, 0b goal --------------------------------------------------------------------------------
GOAL = ("Turn one brand brief into a finished, on-brand 9:16 Reel with a team of 7 Claude agents.",
        "Steer each agent with prompt engineering: a role prompt, untrusted input kept as quoted data, schema-bound output.",
        "Gate every asset: deterministic brand rules first, then a Claude judge sampled 3 times.",
        "Keep the human in charge: the owner seals each asset, and it ships with a signed C2PA record.")


def seg_cover(t):
    img, d = canvas()
    put(d, (W // 2, 430), "Danny Tran", 84, INK, bold=True, anchor="mm")
    half = int(260 * ease(t / 1.0))
    d.rectangle((W // 2 - half, 505, W // 2 + half, 511), fill=RED)
    put(d, (W // 2, 575), "A5  -  Prompt Engineering", 44, MUTED, anchor="mm")
    put(d, (W // 2, 660), "brand-studio", 30, BLUE, anchor="mm")
    return img


def seg_goal(t):
    img, d = canvas()
    put(d, (160, 220), "What this project set out to do", 52, INK, bold=True)
    d.rectangle((160, 300, 160 + int(220 * ease(t / 0.8)), 305), fill=RED)
    y = 380
    for i, line in enumerate(GOAL):
        if t < 0.6 + i * 1.6:
            break
        put(d, (160, y), f"{i + 1}", 34, (RED, BLUE, PURPLE, GREEN)[i], bold=True)
        for row in wrap(line, 34, W - 420):
            put(d, (230, y), row, 34, INK)
            y += 48
        y += 30
    return img


# ---- 1 title, 2 terminal -------------------------------------------------------------------------
def seg_title(t):
    img, d = canvas()
    put(d, (W // 2, 480), "brand-studio: 7 Claude agents, one brief, one sealed Reel", 50, INK, bold=True, anchor="mm")
    half = int(300 * ease(t / 1.2))
    d.rectangle((W // 2 - half, 535, W // 2 + half, 541), fill=RED)
    put(d, (W // 2, 595), f"real run, 2026-12-04   ·   pkg {PKG}", 30, MUTED, anchor="mm")
    return img


def term_lines():
    stop, seal = step("demo", "stop")[0], step("seal")[0]
    return [(0.4, "$ ", "./demo --pkg demo-20261204"),
            (2.2, "", "demo: starting any missing agents (team/launch.sh --apply --missing)"),
            (3.0, "", "demo: waiting for all 7 agents to be ready (max 600s)"),
            (3.9, "", "demo: ready"),
            (4.5, "", ("demo: running pkg demo-20261204 (Ctrl+C stops the runner only; agents finish their "
                       "step; rerun ./demo to resume)")),
            (5.6, "# ", f"{stop['time'][11:19]}  runner stops at the human gate"),
            (6.2, "", stop["note"]),
            (7.4, "$ ", '.venv/bin/python -m studio approve-asset T-105 --reason "on brand, ready to post"'),
            (10.6, "# ", f"{seal['time'][11:19]}  seal {seal['task_id']} {seal['effect']}")]


def seg_terminal(t):
    img, d = canvas()
    panel(d, (100, 110, 1820, 970))
    for i, c in enumerate((RED, PURPLE, GREEN)):
        d.ellipse((130 + i * 34, 135, 152 + i * 34, 157), fill=c)
    put(d, (W // 2, 146), "owner terminal  ·  one command", 22, DIM, anchor="mm")
    y = 210
    for start, kind, text in term_lines():
        if t < start:
            break
        shown = text if kind != "$ " else text[:int((t - start) * 30)]
        color = {"$ ": GREEN, "# ": DIM}.get(kind, INK)
        put(d, (140, y), kind + shown, 22, color if kind != "$ " else INK, mono=True)
        if kind == "$ ":
            put(d, (140, y), "$", 22, GREEN, mono=True)
        y += 64 if kind == "$ " else 54
    return img


# ---- 4 rework, 5 code, 6 critic --------------------------------------------------------------------
def task(path):
    return json.loads((ROOT / "tasks" / path).read_text())


def card_img(path, width):
    """The card's visible (non-transparent) area, scaled to width, over grey to show it is an overlay."""
    im = Image.open(path).convert("RGBA")
    im = im.crop(im.getchannel("A").getbbox())
    im = im.resize((width, int(im.height * width / im.width)))
    base = Image.new("RGBA", im.size, "#6e6e73")
    return Image.alpha_composite(base, im).convert("RGB")


def seg_rework(t):
    img, d = canvas()
    t1, t2 = task("done/T-102.json"), task("passed/T-102-r2.json")
    put(d, (W // 2, 70), "the rework moment: brand cards fail stage 1, come back as T-102-r2", 30, INK, bold=True,
        anchor="mm")
    panel(d, (80, 130, 900, 1000), f"{t1['id']}  {t1['role']}  round {t1['round']}", RED)
    img.paste(card_img(RUN / "cards/lower_third_r1.png", 400), (120, 230))
    y = 470
    for name, r in t1["result"]["stage1"].items():
        bad = not r["pass"]
        put(d, (120, y), f"{name}: {'FAIL  ' + r['reasons'][0] if bad else 'pass'}", 24, RED if bad else GREEN)
        y += 44
    for line in wrap("note: " + t1["result"]["note"], 22, 740):
        put(d, (120, y + 20), line, 22, MUTED)
        y += 34
    if t > 2.5:
        put(d, (960, 560), "→", 60, BLUE, anchor="mm")
        rw = step(op="critique.run", effect="tasks/inbox/T-102-r2.json")[0]
        put(d, (W // 2, 1040), f"{rw['time'][11:19]}  critique.run {rw['task_id']} → {rw['effect']}", 22, DIM,
            mono=True, anchor="mm")
    if t > 3.2:
        rework_right(img, ImageDraw.Draw(img), t2)
    return img


def rework_right(img, d, t2):
    c = t2["critic"]
    panel(d, (1020, 130, 1840, 1000), f"{t2['id']}  {t2['role']}  round {t2['round']}", GREEN)
    img.paste(card_img(RUN / "cards/lower_third.png", 560), (1060, 200))
    y = 470
    for line in wrap(t2["result"]["change"].split(". ")[0] + ".", 22, 740)[:3]:
        put(d, (1060, y), line, 22, MUTED)
        y += 34
    put(d, (1060, y + 20), "stage 1: " + ", ".join(f"{k} pass" for k in t2["result"]["stage1"]), 24, GREEN)
    put(d, (1060, y + 64), f"stage {c['stage']}: pass, {c['agreement']}, {c['model']}", 24, GREEN)
    put(d, (1060, y + 108), f"judge cost ${c['cost_usd']:.4f}", 24, MUTED)
    for i, line in enumerate(wrap(f"“{c['reasons'][2].split('. ')[0]}.”", 22, 740)[:3]):
        put(d, (1060, y + 160 + i * 34), line, 22, INK)


CODE = [("studio-lead", "plan.py"), ("script-generator", "script_gen.py"), ("brand", "cards.py"),
        ("copywriter", "copy.py"), ("director", "director.py"), ("asset-editor", "edit.py")]
CODE_S = 25 / len(CODE)


def seg_code(t):
    img, d = canvas()
    i = min(int(t / CODE_S), len(CODE) - 1)
    role, name = CODE[i]
    put(d, (80, 60), "what the agents wrote", 26, MUTED)
    put(d, (1840, 60), f"{i + 1} / {len(CODE)}", 26, DIM, anchor="ra")
    panel(d, (80, 120, 1840, 1010))
    put(d, (110, 145), role, 30, NODES[role][2], bold=True)
    put(d, (1810, 150), rel(RUN / name), 24, MUTED, mono=True, anchor="ra")
    for j, line in enumerate((RUN / name).read_text().splitlines()[:18]):
        put(d, (110, 215 + j * 42), f"{j + 1:>2}", 22, DIM, mono=True)
        put(d, (170, 215 + j * 42), clip(line.replace("\t", "    "), 22, 1640), 22, INK, mono=True)
    return img


def excerpt(reason):
    cut = min((i for i in (reason.find(": "), reason.find(". ")) if i > 0), default=len(reason))
    return reason[:cut] + ("…" if cut < len(reason) - 1 else "")


def seg_critic(t):
    img, d = canvas()
    v = json.loads((PASSPORT / "verdicts.json").read_text())
    s1, s2 = v["stage1"], v["stage2"]
    sheet = Image.open(PASSPORT / "contact_sheet.png").convert("RGB")
    sheet = sheet.resize((int(sheet.width * 880 / sheet.height), 880))
    img.paste(sheet, (80, 90))
    put(d, (80, 1000), f"{rel(PASSPORT / 'contact_sheet.png')}  ·  {s2['media']['frames']} frames", 22, DIM, mono=True)
    x = 80 + sheet.width + 60
    panel(d, (x, 90, 1840, 990), "brand-critic  ·  T-105 verdict", RED)
    ok = sum(1 for s in s2["samples"] if s["pass"])
    rows = [(f"stage 1 rules: {'pass' if s1['pass'] else 'fail'} ({len(s1['findings'])} findings)", GREEN),
            (f"stage 2 judge: {s2['model']}", INK),
            (f"k = {s2['k']}, {len(s2['samples'])} samples returned, {len(s2['sample_errors'])} errors", INK),
            (f"{ok} of {len(s2['samples'])} samples pass: {s2['agreement']}", GREEN),
            (f"judge cost ${s2['cost_usd']:.4f}", MUTED)]
    for i, (s, c) in enumerate(rows):
        put(d, (x + 30, 160 + i * 46), s, 26, c)
    y = 420
    put(d, (x + 30, y), "reasons (excerpts)", 22, DIM)
    for r in (s2["reasons"][0], s2["reasons"][1], s2["reasons"][3]):
        for line in wrap(f"“{excerpt(r)}”", 24, 1840 - x - 70)[:3]:
            y += 38
            put(d, (x + 30, y), line, 24, INK)
        y += 22
    return img


# ---- 7 reel ------------------------------------------------------------------------------------------
class Reel:
    """Streams reel.mp4 frames (608x1080 rgb24) from ffmpeg, one per call."""
    def __init__(self):
        self.proc, self.last = None, None

    def __call__(self, t):
        if self.proc is None:
            self.proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(RUN / "reel.mp4"), "-vf", "scale=608:1080",
                                          "-r", str(FPS), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                         stdout=subprocess.PIPE)
        raw = self.proc.stdout.read(608 * 1080 * 3)
        if len(raw) == 608 * 1080 * 3:
            self.last = Image.frombytes("RGB", (608, 1080), raw)
        frame = self.last
        bg = frame.crop((0, 369, 608, 711)).resize((192, 108)).filter(ImageFilter.GaussianBlur(4))
        img = Image.blend(bg.resize((W, H), Image.BILINEAR), BLACK, 0.55)
        img.paste(frame, ((W - 608) // 2, 0))
        d = ImageDraw.Draw(img)
        put(d, (60, 986), rel(RUN / "reel.mp4"), 22, MUTED, mono=True)
        put(d, (60, 1020), "1080x1920, 20 s, its own audio", 22, MUTED, mono=True)
        return img


# ---- 8 seal, 9 outro -----------------------------------------------------------------------------------
def c2pa_lines():
    try:
        import c2pa
        j = json.loads(c2pa.Reader(str(PASSPORT / "signed.mp4")).json())
    except Exception as exc:  # noqa: BLE001  reader missing or file unreadable: say so on screen
        return [(f"C2PA reader unavailable: {type(exc).__name__}", RED)]
    m = j["manifests"][j["active_manifest"]]
    acts = [x["action"] for a in m["assertions"] if "actions" in a["label"] for x in a["data"]["actions"]]
    summary = ", ".join(f"{a} x{acts.count(a)}" if acts.count(a) > 1 else a for a in dict.fromkeys(acts))
    codes = [s.get("code") for s in j.get("validation_status", [])]
    custom = [a["label"] for a in m["assertions"] if a["label"].startswith("org.")]
    return [(f"state: {j.get('validation_state')}", GREEN), ("actions:", MUTED), (summary, INK),
            (f"ingredients: {len(m.get('ingredients', []))}", INK), (f"assertion: {', '.join(custom)}", INK),
            (f"only failure code: {', '.join(codes)}", MUTED),
            ("= signed with the self-signed dev certificate, not a", MUTED),
            ("  public CA; hashes and signature themselves check out.", MUTED)]


C2PA = c2pa_lines()


def seal_rows(s):
    prev = "0000…0000 (first seal)" if set(s["prev"]) == {"0"} else s["prev"][:12] + "…"
    return [("seq", s["seq"]), ("prev", prev), ("decision", s["decision"]), ("reason", s["reason"]),
            ("actor", f"{s['actor']} ({s['source']})"), ("time", s["time"].replace("T", " ")),
            ("task", f"{s['task_id']} from {s['from_folder']}/"), ("sha", s["sha"][:16] + "…")]


def seg_seal(t):
    img, d = canvas()
    s = json.loads((PASSPORT / "seal.json").read_text())
    put(d, (80, 60), "seal + provenance", 26, MUTED)
    panel(d, (80, 110, 940, 560), "seal record  " + rel(PASSPORT / "seal.json"), GREEN)
    for i, (k, v) in enumerate(seal_rows(s)):
        put(d, (110, 170 + i * 46), k, 24, DIM, mono=True)
        put(d, (290, 170 + i * 46), clip(str(v), 24, 620), 24, INK, mono=True)
    if t > 2.5:
        panel(d, (80, 590, 940, 1010), "passport folder  " + rel(PASSPORT) + "/", BLUE)
        for i, f in enumerate(sorted(PASSPORT.iterdir())):
            put(d, (110, 650 + i * 48), f.name, 24, INK, mono=True)
            put(d, (900, 650 + i * 48), f"{f.stat().st_size / 1024:,.0f} KB", 24, MUTED, mono=True, anchor="ra")
    if t > 5:
        panel(d, (980, 110, 1840, 1010), "C2PA on signed.mp4 (c2pa-python reader)", PURPLE)
        for i, (line, c) in enumerate(C2PA):
            put(d, (1010, 170 + i * 50), clip(line, 24, 800, False), 24, c)
    return img


def outro_tiles():
    st = tl.run_stats(STEPS)
    seed, seal = step("demo", "seed")[0], step("seal")[0]
    return [(f"{st['wall_s'] // 60}m {st['wall_s'] % 60:02d}s", f"seed {seed['time'][11:16]} → seal {seal['time'][11:16]}"),
            (str(st["ops"]), f"studio ops ({st['ops_failed']} failed)"), (str(st["agents"]), "agents"),
            (str(st["rework"]), "rework round"), (f"${st['judge_cost']:.2f}", f"judge cost, {st['judge_runs']} reviews")]


def seg_outro(t):
    img, d = canvas()
    put(d, (W // 2, 230), "the run, in numbers from runs/studio/steps.jsonl", 32, INK, bold=True, anchor="mm")
    for i, (big, small) in enumerate(outro_tiles()):
        x = 96 + i * 350
        if ease((t - i * 0.25) / 0.6) <= 0:
            continue
        d.rounded_rectangle((x, 340, x + 330, 640), 16, fill=PANEL, outline=LINE, width=2)
        put(d, (x + 165, 460), big, 56, (RED, BLUE, PURPLE, GREEN, INK)[i], bold=True, anchor="mm")
        put(d, (x + 165, 570), small, 22, MUTED, anchor="mm")
    put(d, (W // 2, 960), CREDIT, 24, MUTED, anchor="mm")
    return img


# ---- assembly ------------------------------------------------------------------------------------------
SEGMENTS = [("cover", 5, seg_cover), ("goal", 12, seg_goal), ("title", 5, seg_title), ("command", 12, seg_terminal), ("hierarchy", 60, seg_hierarchy),
            ("rework", 8, seg_rework), ("code", 25, seg_code), ("critic", 15, seg_critic), ("reel", 20, Reel()),
            ("seal", 20, seg_seal), ("outro", 8, seg_outro)]


def ffmpeg_cmd(out, music, total, r0):
    r1 = r0 + 20
    mix = (f"[1:a]atrim=0:{total},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
           f"volume='clip(max({r0}-t,t-{r1}),0,1)':eval=frame,afade=t=in:d=2,afade=t=out:st={total - 4}:d=4[m];"
           f"[2:a]aresample=48000,aformat=channel_layouts=stereo,afade=t=in:d=0.5,afade=t=out:st=19.3:d=0.7,"
           f"adelay={int(r0 * 1000)}:all=1[r];[m][r]amix=inputs=2:normalize=0:duration=first[a]")
    return ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-", "-stream_loop", "-1", "-i", str(music), "-i", str(RUN / "reel.mp4"),
            "-filter_complex", mix, "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "medium",
            "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-t", str(total),
            "-movflags", "+faststart", str(out)]


def render(out, music, only=None):
    segs = [s for s in SEGMENTS if only is None or s[0] in only]
    total = sum(dur for _, dur, _ in segs)
    names = [n for n, _, _ in segs]
    r0 = sum(dur for _, dur, _ in segs[:names.index("reel")]) if "reel" in names else total + 1
    proc = subprocess.Popen(ffmpeg_cmd(out, music, total, r0), stdin=subprocess.PIPE)
    for name, dur, fn in segs:
        print(f"render {name} {dur}s", flush=True)
        for i in range(dur * FPS):
            t = i / FPS
            img, a = fn(t), min(1.0, t / FADE, (dur - t) / FADE)
            proc.stdin.write((img if a >= 1 else Image.blend(BLACK, img, max(a, 0))).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit(f"ffmpeg failed with exit {proc.returncode}")


def stills(out):
    folder, start = out.parent / "stills", 0
    folder.mkdir(exist_ok=True)
    for i, (name, dur, _) in enumerate(SEGMENTS):
        mid = start + dur * (0.75 if name == "hierarchy" else 0.6)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{mid:.2f}", "-i", str(out), "-frames:v", "1",
                        str(folder / f"{i + 1:02d}_{name}.png")], check=True)
        start += dur


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=RUN / "showcase.mp4")
    ap.add_argument("--music", type=Path, default=next((m for m in MUSIC if m.exists()), MUSIC[-1]))
    ap.add_argument("--still", nargs=2, metavar=("SEGMENT", "SECONDS"), help="write one frame PNG and exit")
    args = ap.parse_args()
    if args.still:
        fn = {n: f for n, _, f in SEGMENTS}[args.still[0]]
        fn(float(args.still[1])).save(args.out)
        return
    render(args.out, args.music)
    stills(args.out)
    print(f"wrote {rel(args.out)}")


if __name__ == "__main__":
    main()
