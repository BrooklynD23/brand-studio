"""Pure card model: Agent tuples in, ranked Cards and selection logic out.
Plan section 1.6. No I/O, no curses."""
from dataclasses import dataclass

from herd_tui import config
from herd_tui.herdr import Agent

_LAST_NUMBER = 99  # sort key for cards with no number
_EXTRA_NUMBERS = (8, 9)  # non-roster agents, in list order, then None


@dataclass(frozen=True)
class Card:
    name: str
    number: int | None
    kind: str
    state: str
    raw_status: str
    pane_id: str
    since: float | None


def _state(agent: Agent) -> str:
    if not agent.ready and agent.status in ("idle", "unknown"):
        return "starting"
    return agent.status


def _card(agent: Agent, number: int | None, since: float | None) -> Card:
    return Card(agent.name, number, agent.kind, _state(agent),
                agent.raw_status, agent.pane_id, since)


def build_cards(agents, roster, since_map, now) -> tuple[Card, ...]:
    """One card per roster name (MISSING if absent) plus extra agents."""
    by_name = {a.name: a for a in agents}
    cards = []
    for n, name in enumerate(roster, 1):
        agent = by_name.get(name)
        since = since_map.get(name)
        if agent is None:
            cards.append(Card(name, n, "unknown", "missing", "missing", "", since))
        else:
            cards.append(_card(agent, n, since))
    extras = [a for a in agents if a.name not in roster]
    for i, agent in enumerate(extras):
        number = _EXTRA_NUMBERS[i] if i < len(_EXTRA_NUMBERS) else None
        cards.append(_card(agent, number, since_map.get(agent.name)))
    return tuple(cards)


def rank(cards) -> tuple[Card, ...]:
    return tuple(sorted(cards, key=lambda c: (
        config.STATES[c.state][3], c.number or _LAST_NUMBER, c.name)))


def attention(cards) -> tuple[Card, ...]:
    return rank([c for c in cards if c.state in config.ATTENTION])


def track_since(prev, cards, now) -> dict:
    """New {name: since}. Same state keeps its time; change -> now; first sighting -> None."""
    old = {c.name: c for c in prev}
    out = {}
    for c in cards:
        was = old.get(c.name)
        if was is None:
            out[c.name] = None
        else:
            out[c.name] = was.since if was.state == c.state else now
    return out


def changes(prev_cards, cards) -> tuple[tuple[str, str, str], ...]:
    """(name, old_state, new_state) for cards whose state changed. () on first poll."""
    if not prev_cards:
        return ()
    old = {c.name: c.state for c in prev_cards}
    return tuple((c.name, old[c.name], c.state)
                 for c in cards if c.name in old and old[c.name] != c.state)


def _index(cards, name) -> int | None:
    return next((i for i, c in enumerate(cards) if c.name == name), None)


def move(cards, selected, delta) -> str:
    """Selected name moved by delta in card order; clamps, no wrap."""
    if not cards:
        return selected
    i = _index(cards, selected) or 0
    return cards[max(0, min(len(cards) - 1, i + delta))].name


def next_alert(cards, selected) -> str:
    """Next attention card after selected, wrapping; unchanged if none."""
    start = _index(cards, selected)
    start = -1 if start is None else start
    n = len(cards)
    for step in range(1, n + 1):
        card = cards[(start + step) % n]
        if card.state in config.ATTENTION:
            return card.name
    return selected


def by_number(cards, n) -> str | None:
    return next((c.name for c in cards if c.number == n), None)


def keep_selection(cards, selected, old_index) -> str | None:
    """Same name if still present, else the card now at the clamped old index."""
    if not cards:
        return None
    if _index(cards, selected) is not None:
        return selected
    return cards[max(0, min(len(cards) - 1, old_index))].name
