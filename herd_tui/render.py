"""Pure text for herd_tui: screens as (text, style_key) lines, plain sentences.
Plan section 2 with section 8 amendments (no banner, default and mono themes,
East Asian width, plain mode drops rule lines). No I/O, no curses."""
import re
import unicodedata

from herd_tui import config

_CTRL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]")
_RULE_EDGE = "-=+| " + "".join(map(chr, range(0x2500, 0x2580)))
_LABEL_W, _STATE_W = 13, 8


def clean(text: str) -> str:
    """Tabs become spaces; C0/C1 controls (ESC, BEL, newline) are removed."""
    return _CTRL.sub("", text.replace("\t", " "))


def _w(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def width(text: str) -> int:
    return sum(_w(c) for c in text)


def fit(text: str, cols: int) -> str:
    """Cut to cols display columns, ending in ~ when cut."""
    if width(text) <= cols:
        return text
    out, used = "", 0
    for ch in text:
        if used + _w(ch) > cols - 1:
            break
        out, used = out + ch, used + _w(ch)
    return out + "~"


def pad(text: str, cols: int, right: bool = False) -> str:
    text = fit(text, cols)
    gap = " " * (cols - width(text))
    return gap + text if right else text + gap


def age(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


def _since(card, now) -> str:
    if card.since is None:
        return "since launch"
    return "for " + age(now - card.since)


def announce(change: tuple[str, str, str], now_hhmm: str) -> str:
    name, old, new = change
    return (f"{now_hhmm} {name}: {config.STATES[old][0]} to "
            f"{config.STATES[new][0]}, {config.STATES[new][1]}.")


def change_line(change: tuple[str, str, str], now_hhmm: str) -> str:
    return f"{now_hhmm} {change[0]} -> {config.STATES[change[2]][0]}"


def status_line(age_s: int) -> str:
    return f"herdr ok, updated {age_s}s ago"


def too_small(cols: int, rows: int) -> list[tuple[str, str]]:
    lines = ["Terminal too small.",
             f"Need {config.MIN_COLS}x{config.MIN_ROWS}, have {cols}x{rows}.",
             "Enlarge it, or run", "./herd --plain", "q quits."]
    return [(fit(t, cols), "plain") for t in lines[:rows]]


def _small(cols: int, rows: int) -> bool:
    return cols < config.MIN_COLS or rows < config.MIN_ROWS


def _rule(cols: int, title: str) -> str:
    head = f"-- {title} "
    return head + "-" * (cols - len(head))


def _glyph(card, frame) -> str:
    if card.state == "working" and frame is not None:
        return config.SPINNER[frame % len(config.SPINNER)]
    return config.STATES[card.state][2]


def _card_lines(card, selected, cols, now, frame):
    label, reason = config.STATES[card.state][:2]
    num = " " if card.number is None else str(card.number)
    mark = ">" if card.name == selected else " "
    style = "selected" if card.name == selected else card.state
    row = (f"{mark}{_glyph(card, frame)} {num} {pad(card.name, cols - 16)} "
           f"{pad(label, _STATE_W, right=True)}")
    out = [(row, style)]
    if card.state in config.ATTENTION:
        out.append((fit(f"       {reason}, {_since(card, now)}", cols), card.state))
    return out


def _body(cards, selected, cols, now, frame):
    """(line, style, is_selected) for both sections."""
    need = [c for c in cards if c.state in config.ATTENTION]
    team = [c for c in cards if c.state not in config.ATTENTION]
    out = []
    for title, group in (("NEEDS YOU", need), ("TEAM", team)):
        if not group:
            continue
        out.append((_rule(cols, f"{title} ({len(group)})"), "header", False))
        for c in group:
            out += [(t, s, c.name == selected)
                    for t, s in _card_lines(c, selected, cols, now, frame)]
    return out


def _window(body, rows):
    marked = [i for i, b in enumerate(body) if b[2]]
    if not marked or len(body) <= rows:
        return body[:rows]
    start = max(0, marked[-1] + 1 - rows)
    return body[min(start, marked[0]):][:rows]


def main_screen(cards, selected, cols, rows, now, frame=None, status="",
                change="") -> list[tuple[str, str]]:
    if _small(cols, rows):
        return too_small(cols, rows)
    need = sum(c.state in config.ATTENTION for c in cards)
    busy = sum(c.state == "working" for c in cards)
    top = [(f"HERD {config.WORKSPACE_LABEL if config.WORKSPACE_ID == 'w3' else ''} {config.WORKSPACE_ID}".replace("  ", " "), "title"),
           ("=" * cols, "rule"),
           (f"{len(cards)} agents, {need} need you, {busy} busy", "summary")]
    help_rows = (["Up/Dn move Enter open ? help", "d details  n next alert q quit"]
                 if rows >= config.HELPBAR_FULL_MIN_ROWS else ["? help  q quit"])
    foot = [("-" * cols, "rule"), (status, "plain")]
    if change:
        foot.append((change, "plain"))
    foot += [(t, "plain") for t in help_rows]
    room = max(0, rows - len(top) - len(foot))
    body = _window(_body(cards, selected, cols, now, frame), room)
    return [(fit(t, cols), s) for t, s in top + [(t, s) for t, s, _ in body] + foot]


def detail_screen(card, output, cols, rows, now, total, ready, focused,
                  frame=None) -> list[tuple[str, str]]:
    if _small(cols, rows):
        return too_small(cols, rows)
    label, reason = config.STATES[card.state][:2]
    num = "-" if card.number is None else card.number
    yn = {True: "yes", False: "no"}
    head = [
        ("< Esc".ljust(12) + f"AGENT {num} of {total}", "title"),
        ("=" * cols, "rule"),
        (f"{pad(card.name, 16)} {_glyph(card, frame)} {label}", card.state),
        (f"{reason}, {_since(card, now)}", card.state),
        (f"{('kind ' + card.kind):<15}pane {card.pane_id}", "plain"),
        (f"{('ready ' + yn[ready]):<15}focused {yn[focused]}", "plain"),
        (_rule(cols, f"LAST OUTPUT ({config.DETAIL_LINES} lines) "), "header"),
    ]
    foot = [("-" * cols, "rule"), ("Enter open agent here", "plain"),
            ("  (come back: Ctrl+B then Q)", "plain"),
            ("a all panes in Herdr", "plain"), ("Esc back  ? help  q quit", "plain")]
    room = min(config.DETAIL_LINES, rows - len(head) - len(foot))
    text = [clean(ln) for ln in output.splitlines()]
    shown = text[-room:] if room else []
    shown += [""] * (room - len(shown))
    return [(fit(t, cols), s) for t, s in head + [(t, "plain") for t in shown] + foot]


def _box(cols: int, title: str) -> str:
    head = f"+-- {title} "
    return head + "-" * (cols - len(head) - 1) + "+"


def _boxed(text: str, cols: int) -> str:
    return "| " + pad(text, cols - 3) + "|"


def help_screen(cols, rows) -> list[tuple[str, str]]:
    if _small(cols, rows):
        return too_small(cols, rows)
    vw = cols - 3 - _LABEL_W
    lines = [(_box(cols, "HELP"), "header")]
    for label, keys in config.HELP_ROWS:
        label = " " + label if label[0].islower() else label
        lines.append((_boxed(label.ljust(_LABEL_W) + keys.ljust(vw), cols), "plain"))
    lines.append((_box(cols, "STATES"), "header"))
    for key, (label, reason, glyph, _, _) in config.STATES.items():
        extra = " (spins)" if key == "working" else ""
        lines.append((_boxed(f"{glyph} {label:<{_STATE_W}} {reason}{extra}", cols), key))
    lines.append((_box(cols, "Esc or ? closes"), "header"))
    if len(lines) > rows:  # ponytail: clips middle; scroll help if 12-row use matters
        lines = lines[:rows - 1] + lines[-1:]
    return [(fit(t, cols), s) for t, s in lines]


def plain_card(card, now) -> str:
    """One sentence, e.g. '5 copywriter: BLOCKED, needs input, since launch.'"""
    label, reason = config.STATES[card.state][:2]
    num = "" if card.number is None else f"{card.number} "
    tail = f", {reason}, {_since(card, now)}" if card.state in config.ATTENTION else ""
    return f"{num}{card.name}: {label}{tail}."


def plain_text(lines) -> list[str]:
    """Screen lines for plain mode: rule and box lines dropped, edges trimmed."""
    out = []
    for text, _ in lines:
        trimmed = text.strip(_RULE_EDGE)
        if trimmed:
            out.append(trimmed)
    return out
