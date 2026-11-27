"""Curses cockpit for herd_tui. Plan sections 1.7, 1.8, 2, 3, 4 and section 8
amendment 4. All text comes from render.py; every herdr call goes through herdr.py.

Entry point: run(None, args) owns the terminal and returns the exit code.
"""
import curses
import logging
import os
import time

from herd_tui import autostart, config, herdr, model, render

log = logging.getLogger(__name__)

MAIN, DETAIL, HELP = "main", "detail", "help"
QUIT_MSG = "Quit. Agents keep running."
_ESC_DELAY_MS = 25
_ENTER = ("\n", "\r", curses.KEY_ENTER)
_BACK = ("\x1b", "\x7f", "\x08", curses.KEY_LEFT, curses.KEY_BACKSPACE)
_HELP = ("?", curses.KEY_F1)
_ABORT_KEY = ord("X")
_SEAL_KEY = "v"
_ESC = 27
_ERASE = (127, 8, curses.KEY_BACKSPACE)
_DIGITS = tuple("123456789")
_COLOURS = {"red": curses.COLOR_RED, "magenta": curses.COLOR_MAGENTA,
            "green": curses.COLOR_GREEN, "cyan": curses.COLOR_CYAN}


def run(stdscr, args) -> int:
    """Run the cockpit. Returns the exit code: 0 for q, 130 for Ctrl+C.

    stdscr None: take the terminal with curses.wrapper, then print QUIT_MSG
    once curses is gone. args needs .theme ("default" or "mono", NO_COLOR
    already applied) and .reduced_motion (bool, HERD_REDUCED_MOTION applied).
    """
    if stdscr is None:
        code = curses.wrapper(run, args)
        print(QUIT_MSG)
        return code
    try:
        _App(stdscr, args).loop()
    except KeyboardInterrupt:
        return 130
    return 0


def _token(key: int):
    """Letters fold to lower case (only Abort, capital X, is checked before folding); special keys stay ints."""
    return chr(key).lower() if 0 < key < 256 else key


def _cursor(visible: int) -> None:
    try:
        curses.curs_set(visible)
    except curses.error:
        pass  # terminal has no caret control; focus is still shown by > and reverse


def _init_colour() -> bool:
    """Colour pairs on the terminal's own background. False: use mono attributes."""
    if not curses.has_colors():
        return False
    try:
        curses.start_color()
        curses.use_default_colors()
    except curses.error:
        log.info("terminal refused default colours; using mono")
        return False
    for pair, spec in enumerate(config.STATES.values(), 1):
        if spec[4] in _COLOURS:
            curses.init_pair(pair, _COLOURS[spec[4]], -1)
    return True


def _attrs(theme: str, colour: bool) -> dict:
    """style_key -> curses attribute. Attention states bold; never A_DIM or A_BLINK."""
    mono = theme == "mono" or not colour
    out = {"title": curses.A_BOLD, "selected": curses.A_REVERSE,
           "header": curses.A_UNDERLINE if mono else curses.A_BOLD}
    for pair, (key, spec) in enumerate(config.STATES.items(), 1):
        bold = key in config.ATTENTION or spec[4].endswith("+bold")
        attr = curses.A_BOLD if bold else curses.A_NORMAL
        if not mono and spec[4] in _COLOURS:
            attr |= curses.color_pair(pair)
        out[key] = attr
    return out


def _put(win, y: int, text: str, attr: int, room: int) -> None:
    """addstr that never raises and never runs past room columns."""
    text = render.clean(text)
    while render.width(text) > room:
        text = text[:-1]
    try:
        win.addstr(y, 0, text, attr)
    except curses.error:
        pass  # off-screen during a resize race; the next frame redraws it


class _App:
    """One cockpit session. Focus is the selected agent's name, never a row index."""

    def __init__(self, stdscr, args) -> None:
        self.scr = stdscr
        self.theme = args.theme if args.theme in config.THEMES else config.THEMES[0]
        self.motion = not args.reduced_motion
        self.views = [MAIN]  # stack: MAIN, then DETAIL, then HELP
        self.cards: tuple = ()
        self.agents: tuple = ()
        self.selected: str | None = None
        self.output = ""  # detail view pane text
        self.change = ""  # last status change line
        self.error = ""  # last poll error, "" when the last poll worked
        self.notice = ""  # attach/focus error, cleared by the next key
        self.takeover: str | None = None  # agent name while the y/n prompt is up
        self.aborting = False  # True while the abort y/n prompt is up
        self.sealing: str | None = None  # typed seal line while the v prompt is up
        self.last_ok: float | None = None
        self.next_poll = 0.0
        curses.set_escdelay(_ESC_DELAY_MS)
        _cursor(1)
        stdscr.keypad(True)
        stdscr.timeout(int(config.FRAME_S * 1000))
        self.colour = _init_colour()
        self.attrs = _attrs(self.theme, self.colour)

    def loop(self) -> None:
        while True:
            key = self.scr.getch()
            if key != -1 and not self._key(key):
                return  # q is checked before any poll
            if time.monotonic() >= self.next_poll:
                self._poll()
            self._draw()

    # --- keys (plan section 3) ---------------------------------------------

    def _key(self, key: int) -> bool:
        """Handle one key. False means quit."""
        if self.sealing is not None:  # before q and case folding: the prompt takes every key as typed
            self._seal_key(key)
            return True
        k = _token(key)
        if k == "q":
            return False
        if key == curses.KEY_RESIZE:
            curses.update_lines_cols()
            self.scr.clear()
            return True
        self.notice = ""
        if self.takeover is not None:
            self._answer(k)
            return True
        if self.aborting:
            self._answer_abort(k)
            return True
        if key == _ABORT_KEY:  # capital X only: the one case-sensitive key, hard to hit by accident
            self.aborting = True
            return True
        if k == _SEAL_KEY:
            self.sealing = ""
            return True
        handler = {MAIN: self._main_key, DETAIL: self._detail_key,
                   HELP: self._help_key}[self.views[-1]]
        handler(k)
        return True

    def _main_key(self, k) -> None:
        if k in ("k", curses.KEY_UP):
            self.selected = model.move(self.cards, self.selected, -1)
        elif k in ("j", curses.KEY_DOWN):
            self.selected = model.move(self.cards, self.selected, 1)
        elif k in ("n", "\t"):
            self.selected = model.next_alert(self.cards, self.selected)
        elif k in ("d", curses.KEY_RIGHT):
            if self.selected is not None:
                self.views.append(DETAIL)
                self._fetch_output()
        else:
            self._shared_key(k)

    def _detail_key(self, k) -> None:
        if k in _BACK:
            self.views.pop()
        else:
            self._shared_key(k)

    def _help_key(self, k) -> None:
        if k in _BACK or k in _HELP:
            self.views.pop()

    def _shared_key(self, k) -> None:
        """Keys that act the same in MAIN and DETAIL."""
        if k in _ENTER:
            self._open()
        elif k == "a":
            self._full_ui()
        elif k == "r":
            self.next_poll = 0.0
        elif k == "t":
            i = config.THEMES.index(self.theme)
            self.theme = config.THEMES[(i + 1) % len(config.THEMES)]
            self.attrs = _attrs(self.theme, self.colour)
        elif k == "m":
            self.motion = not self.motion
        elif k in _HELP:
            self.views.append(HELP)
        elif k in _DIGITS:
            self.selected = model.by_number(self.cards, int(k)) or self.selected
            if self.views[-1] == DETAIL:
                self._fetch_output()

    def _answer(self, k) -> None:
        """Take-over prompt: y takes over; any other key cancels it."""
        name, self.takeover = self.takeover, None
        if k == "y":
            self._open(takeover=True, name=name)

    def _answer_abort(self, k) -> None:
        """Abort prompt: y runs studio abort as the owner; any other key cancels it."""
        self.aborting = False
        self.change = autostart.abort_studio() if k == "y" else "Abort cancelled."

    def _seal_key(self, key: int) -> None:
        """v prompt: printable keys type, Backspace erases, Esc cancels, Enter runs seal_line."""
        if key == _ESC:
            self.sealing, self.change = None, "Seal cancelled."
        elif key in _ERASE:
            self.sealing = self.sealing[:-1]
        elif key in (10, 13, curses.KEY_ENTER):
            line, self.sealing = self.sealing, None
            self.change = autostart.seal_line(line)
        elif 32 <= key < 127:
            self.sealing += chr(key)

    # --- herdr: attach, focus, poll -----------------------------------------

    def _open(self, takeover: bool = False, name: str | None = None) -> None:
        """Enter: attach full-screen, or focus the pane when already inside Herdr."""
        name = name or self.selected
        if name is None:
            return
        try:
            if os.environ.get("HERDR_PANE_ID"):
                herdr.focus(name)  # never nest Herdr inside itself
            else:
                self._suspended(herdr.attach_argv(name, takeover),
                                f"Opening {name}. Come back: Ctrl+B then Q.")
        except herdr.HerdrError as err:
            if config.TAKEOVER_MARKER in str(err) and not takeover:
                log.info("%s has another client; asking to take over", name)
                self.takeover = name
            else:
                self.notice = str(err)
        self.next_poll = 0.0  # focus stays on name: selection is keyed by name

    def _full_ui(self) -> None:
        """a: focus the selected agent, then open the whole Herdr UI."""
        if self.selected is not None:
            try:
                herdr.focus(self.selected)
            except herdr.HerdrError:
                pass  # best effort (MISSING has no pane); herdr.run logged it
        if os.environ.get("HERDR_PANE_ID"):
            return  # already inside Herdr: the focus above is the jump
        try:
            self._suspended(herdr.full_ui_argv(), "Opening Herdr. Come back: Ctrl+B then Q.")
        except herdr.HerdrError as err:
            self.notice = str(err)
        self.next_poll = 0.0

    def _suspended(self, argv: list[str], message: str) -> None:
        """Hand the terminal to herdr; curses comes back even if herdr fails."""
        curses.endwin()
        print(message, flush=True)
        try:
            herdr.run_attached(argv)
        finally:
            curses.flushinp()  # drop keys typed during attach
            self.scr.refresh()  # back to curses mode
            curses.update_lines_cols()
            self.scr.clear()  # herdr drew over the screen: repaint all of it
            _cursor(1)

    def _poll(self) -> None:
        """One herdr agent list. Failure keeps the last good cards and backs off."""
        # ponytail: sync poll on UI thread; move to a thread or events.subscribe
        # if the UI stutters
        now = time.monotonic()
        try:
            agents = herdr.list_agents(config.WORKSPACE_ID)
        except herdr.HerdrError as err:
            log.error("poll failed: %s", err)
            self.error = str(err)
            self.next_poll = now + config.POLL_BACKOFF_S
            return
        self.error, self.last_ok = "", now
        self.next_poll = now + config.POLL_S
        self._update(agents, now)
        if self.views[-1] == DETAIL:
            self._fetch_output()

    def _update(self, agents: tuple, now: float) -> None:
        prev = self.cards
        old_index = next((i for i, c in enumerate(prev) if c.name == self.selected), 0)
        fresh = model.build_cards(agents, config.ROSTER, {}, now)
        since = model.track_since(prev, fresh, now)
        cards = model.rank(autostart.overlay(model.build_cards(agents, config.ROSTER, since, now)))
        found = model.changes(prev, cards)
        if found:
            urgent = min(found, key=lambda ch: config.STATES[ch[2]][3])
            self.change = render.change_line(urgent, time.strftime("%H:%M"))
        self.agents, self.cards = agents, cards
        self.selected = model.keep_selection(cards, self.selected, old_index)

    def _fetch_output(self) -> None:
        if self.selected is None:
            return
        try:
            self.output = herdr.read_agent(self.selected, config.DETAIL_LINES)
        except herdr.HerdrError as err:
            self.output = f"(no output: {err})"

    # --- drawing ------------------------------------------------------------

    def _alert(self) -> tuple[str, str]:
        """(headline, detail) the user must see; ("", "") when all is well."""
        if self.takeover:
            return f"Take over {self.takeover}? y/n", "It is open in another Herdr window."
        if self.aborting:
            return "Abort all studio ops? y/n", "Runs python -m studio abort as the owner."
        if self.sealing is not None:
            return f"Seal: {self.sealing}", "approve ID [reason] or reject ID reason. Enter runs, Esc cancels."
        if self.notice:
            return "herdr ERROR:", self.notice
        if self.error:
            old = ("no data yet" if self.last_ok is None
                   else f"data {int(time.monotonic() - self.last_ok)}s old")
            return f"herdr ERROR, {old}", self.error
        return "", ""

    def _status(self) -> tuple[str, str]:
        """Main view status and change lines."""
        head, detail = self._alert()
        if head:
            return head, detail
        if not any(a.name in config.ROSTER for a in self.agents):
            return f"No team in {config.WORKSPACE_ID}. Press a to open Herdr.", self.change
        age = 0 if self.last_ok is None else int(time.monotonic() - self.last_ok)
        return render.status_line(age), self.change

    def _frame(self) -> int | None:
        return int(time.monotonic() / config.FRAME_S) if self.motion else None

    def _detail(self, cols: int, rows: int) -> list:
        card = next(c for c in self.cards if c.name == self.selected)
        agent = next((a for a in self.agents if a.name == card.name), None)
        lines = render.detail_screen(
            card, self.output, cols, rows, time.monotonic(), len(self.cards),
            bool(agent and agent.ready), bool(agent and agent.focused), self._frame())
        alert = " ".join(t for t in self._alert() if t)
        if alert:
            lines[-1] = (render.fit(alert, cols), "plain")  # detail has no status line
        return lines

    def _screen(self, cols: int, rows: int) -> tuple[list, int]:
        """Lines for the top view plus the caret row (the selected agent)."""
        small = cols < config.MIN_COLS or rows < config.MIN_ROWS
        view = self.views[-1]
        if small or view == HELP:
            # too-small screen is the same for every view
            return render.help_screen(cols, rows), 0
        if view == DETAIL:
            return self._detail(cols, rows), 2
        status, change = self._status()
        lines = render.main_screen(self.cards, self.selected, cols, rows,
                                   time.monotonic(), self._frame(), status, change)
        caret = next((i for i, (_, s) in enumerate(lines) if s == "selected"), 0)
        return lines, caret

    def _draw(self) -> None:
        rows, cols = self.scr.getmaxyx()
        lines, caret = self._screen(cols, rows)
        self.scr.erase()
        for y, (text, style) in enumerate(lines[:rows]):
            room = cols - 1 if y == rows - 1 else cols  # never the bottom-right cell
            _put(self.scr, y, text, self.attrs.get(style, curses.A_NORMAL), room)
        try:
            self.scr.move(min(caret, rows - 1), 0)  # caret follows focus (plan 3.6)
        except curses.error:
            pass
        self.scr.refresh()
