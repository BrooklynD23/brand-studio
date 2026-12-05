"""Plain line mode for screen readers: plan sections 2.4 and 4 (items 2, 4, 7).

One sentence per line. No cursor addressing, no colour, no spinner. select() on
stdin waits for a command; while it waits, herdr is polled every POLL_S and only
state changes are printed, so a screen reader is never flooded.
"""
import codecs
import collections
import os
import select
import sys
import time
from dataclasses import dataclass, replace

from herd_tui import autostart, config, herdr, model, render

PROMPT = "> "
_YES_NO = {True: "yes", False: "no"}
HELP = (
    "Type a command, then Enter.",
    "l lists every agent.",
    "a lists the agents that need you.",
    ("o and a number or name opens that agent, for example o 5. "
     "Come back with Ctrl+B then Q."),
    ("d and a number or name, or a number alone, gives details. "
     "A number alone never opens an agent."),
    "r refreshes now.",
    "X aborts all studio ops; it asks y/n first.",
    "approve and a task id, then an optional reason, approves that one task, for example approve T-012 looks good.",
    "reject and a task id, then a reason, rejects that one task.",
    "seals lists the tasks waiting for approval and checks the seal chain.",
    "h or ? gives this help.",
    "q quits. Agents keep running.",
)


@dataclass(frozen=True)
class _State:
    cards: tuple = ()  # ranked Cards from the last good poll
    agents: tuple = ()  # Agents from the last good poll (ready, focused)
    polled: float = float("-inf")  # monotonic time of the last poll attempt
    ok_at: float | None = None  # monotonic time of the last good poll
    error: str = ""  # last poll error, "" when herdr answered


class _Stdin:
    """Whole lines from fd 0 via os.read, so select() never misses text that
    Python's own stdin buffer swallowed (matters when input is piped)."""

    def __init__(self) -> None:
        self.fd = sys.stdin.fileno()
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        self._tail = ""
        self._lines: collections.deque[str] = collections.deque()
        self._eof = False

    def line(self, timeout: float | None) -> str | None:
        """Next line, or None if timeout passes first. EOFError at end of input."""
        while not self._lines:
            if self._eof:
                raise EOFError
            if not select.select([self.fd], [], [], timeout)[0]:
                return None
            self._fill()
        return self._lines.popleft()

    def _fill(self) -> None:
        data = os.read(self.fd, 4096)
        self._eof = not data
        *done, self._tail = (self._tail + self._decode(data, final=self._eof)).split("\n")
        if self._eof and self._tail:
            done.append(self._tail)
        self._lines.extend(done)


def _say(*lines: str) -> None:
    for text in lines:
        print(render.clean(text), flush=True)


def _prompt() -> None:
    print(PROMPT, end="", flush=True)


def _need(state: _State) -> int:
    return len(model.attention(state.cards))


def _error_line(msg: str, state: _State, now: float) -> str:
    if state.ok_at is None:
        return f"herdr ERROR: {msg}, no data yet."
    return f"herdr ERROR: {msg}, data {render.age(now - state.ok_at)} old."


def _poll(state: _State, now: float) -> tuple[_State, list[str]]:
    """Ask herdr once. Returns the new state and the sentences worth saying:
    each state change, a new error, or recovery. Failed polls keep old cards."""
    try:
        agents = herdr.list_agents(config.WORKSPACE_ID)
    except herdr.HerdrError as err:
        msg = str(err)
        said = [] if msg == state.error else [_error_line(msg, state, now)]
        return replace(state, polled=now, error=msg), said
    fresh = model.build_cards(agents, config.ROSTER, {}, now)
    since = model.track_since(state.cards, fresh, now)
    cards = model.rank(autostart.overlay(model.build_cards(agents, config.ROSTER, since, now)))
    hhmm = time.strftime("%H:%M")
    said = ["herdr ok again."] if state.error else []
    said += [render.announce(c, hhmm) for c in model.changes(state.cards, cards)]
    return _State(cards, agents, now, now, ""), said


def _due(state: _State) -> float:
    """Amendment 3: after a failed poll, retry only every POLL_BACKOFF_S."""
    return state.polled + (config.POLL_BACKOFF_S if state.error else config.POLL_S)


def _listing(state: _State, only_attention: bool) -> list[str]:
    now = time.monotonic()
    cards = model.attention(state.cards) if only_attention else state.cards
    out = [f"{_need(state)} need you."]
    out += [render.plain_card(c, now) for c in cards]
    roster = [c for c in state.cards if c.name in config.ROSTER]
    if roster and all(c.state == "missing" for c in roster):
        out.append(f"No team in {config.WORKSPACE_ID}. "
                   "Start the agents in Herdr, then type r.")
    return out


def _intro(state: _State) -> list[str]:
    return [(f"herd plain mode. Workspace {config.WORKSPACE_ID}, "
             f"{config.WORKSPACE_LABEL}, {len(state.cards)} agents."),
            "Type h for help.", *_listing(state, only_attention=False)]


def _help() -> list[str]:
    order = sorted(config.STATES, key=lambda k: config.STATES[k][3])
    need = [config.STATES[k][0] for k in order if k in config.ATTENTION]
    labels = ", ".join(config.STATES[k][0] for k in order)
    return [*HELP, f"States, most urgent first: {labels}.",
            ", ".join(need[:-1]) + f" and {need[-1]} need you."]


def _find(state: _State, ref: str):
    """Card by fixed number or by name, else None."""
    name = model.by_number(state.cards, int(ref)) if ref.isdecimal() else ref
    return next((c for c in state.cards if c.name == name), None)


def _details(state: _State, card) -> list[str]:
    agent = next((a for a in state.agents if a.name == card.name), None)
    ready = _YES_NO[bool(agent and agent.ready)]
    focused = _YES_NO[bool(agent and agent.focused)]
    out = [render.plain_card(card, time.monotonic()),
           (f"Kind {card.kind}, pane {card.pane_id or 'none'}, "
            f"ready {ready}, focused {focused}.")]
    if card.state == "missing":
        return out
    try:
        raw = herdr.read_agent(card.name, config.DETAIL_LINES)
    except herdr.HerdrError as err:
        return [*out, f"No output: {err}."]
    # Drops frame and rule lines a screen reader would spell out; note it also
    # trims leading - + = | from output lines (amendment 8).
    text = render.plain_text((render.clean(ln), "plain") for ln in raw.splitlines())
    ref = card.number if card.number is not None else card.name
    return [*out, f"Last output, {len(text)} lines:", *text,
            f"End of output. Type o {ref} to open {card.name}."]


def _attach(name: str, stdin: _Stdin) -> bool:
    """Attach on this terminal; offer a take-over on conflict. True if opened."""
    try:
        herdr.run_attached(herdr.attach_argv(name))
        return True
    except herdr.HerdrError as err:
        if config.TAKEOVER_MARKER not in str(err):
            raise
    _say(f"{name} is open in another Herdr window. Take over? y/n")
    if (stdin.line(None) or "").strip().lower() != "y":
        _say(f"Left {name} where it is.")
        return False
    herdr.run_attached(herdr.attach_argv(name, takeover=True))
    return True


def _open(state: _State, card, stdin: _Stdin) -> _State:
    try:
        if os.environ.get("HERDR_PANE_ID"):  # inside Herdr: never nest it
            herdr.focus(card.name)
            _say(f"Herdr now shows {card.name}.")
            return state
        _say(f"Opening {card.name}. Come back with Ctrl+B then Q.")
        if not _attach(card.name, stdin):
            return state
    except herdr.HerdrError as err:
        _say(f"Could not open {card.name}: {err}.")
        return state
    state, said = _poll(state, time.monotonic())
    _say(f"Back in herd. {_need(state)} need you.", *said)
    return state


def _refresh(state: _State) -> _State:
    now = time.monotonic()
    state, said = _poll(state, now)
    if state.error and not said:  # same error as before: say it anyway, asked for
        said = [_error_line(state.error, state, now)]
    _say(*said, *([] if state.error else [f"Refreshed. {_need(state)} need you."]))
    return state


def _agent_command(state: _State, cmd: str, ref: str, stdin: _Stdin) -> _State:
    if not ref:
        _say(f"Type {cmd} and a number or name, for example {cmd} 5.")
        return state
    card = _find(state, ref)
    if card is None:
        _say(f"No agent {ref}. Type l to list them.")
    elif cmd == "o":
        return _open(state, card, stdin)
    else:
        _say(*_details(state, card))
    return state


def _abort(state: _State, stdin: _Stdin) -> _State:
    _say("Abort all studio ops? y/n")
    _prompt()
    answer = stdin.line(None)
    _say(autostart.abort_studio() if (answer or "").strip().lower() == "y" else "Abort cancelled.")
    return state


def _command(state: _State, line: str, stdin: _Stdin) -> _State | None:
    """Run one typed line. None means quit."""
    words = line.strip().lower().split()
    if not words:
        return state
    cmd, ref = words[0], " ".join(words[1:])
    if cmd.isdecimal():  # a bare number gives details, never attach
        cmd, ref = "d", cmd
    if cmd == "q":
        return None
    if line.strip() == "X":
        return _abort(state, stdin)
    if cmd in autostart.SEAL_CMDS:  # raw line: ids and reasons keep their case
        _say(autostart.seal_line(line.strip()))
        return state
    if cmd == "seals":
        _say(autostart.queue_line())
        return state
    if cmd in ("o", "d"):
        return _agent_command(state, cmd, ref, stdin)
    if cmd == "r":
        return _refresh(state)
    replies = {"l": lambda: _listing(state, only_attention=False),
               "a": lambda: _listing(state, only_attention=True),
               "h": _help, "?": _help}
    reply = replies.get(cmd)
    _say(*(reply() if reply else [f"Unknown command {cmd}. Type h for help."]))
    return state


def _loop(state: _State, stdin: _Stdin) -> None:
    """Wait for a line; when none comes by the next poll time, poll and say
    only what changed. Input is checked before every poll (amendment 3)."""
    while True:
        _prompt()
        line = stdin.line(max(0.0, _due(state) - time.monotonic()))
        while line is None:
            state, said = _poll(state, time.monotonic())
            if said:
                _say("", *said)
                _prompt()
            line = stdin.line(max(0.0, _due(state) - time.monotonic()))
        state = _command(state, line, stdin)
        if state is None:
            return


def run() -> int:
    """Plain mode entry. 0 on q or end of input, 130 on Ctrl+C."""
    code = 0
    try:
        state, said = _poll(_State(), time.monotonic())
        _say(*_intro(state), *said)
        _loop(state, _Stdin())
    except EOFError:
        print()
    except KeyboardInterrupt:
        print()
        code = 130
    _say("Quit. Agents keep running.")
    return code
