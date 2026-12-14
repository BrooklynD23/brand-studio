# Local settings for this repo

<!-- kit-map (read by install.py; one "key: path" per line, paths from the repo root)
agent-file: CLAUDE.md AGENTS.md
status: .workflow/STATUS.md
parking: .workflow/PARKING_LOT.md
moves: .workflow/MOVES.md
ledger: .workflow/LEDGER.md
-->

## Where things live

- Status: `.workflow/STATUS.md`
- Parking lot: `.workflow/PARKING_LOT.md`
- Moves log: `.workflow/MOVES.md`
- Ledger: `.workflow/LEDGER.md`

## Local exceptions

- `CLAUDE.md` and `AGENTS.md` keep the same hard rules in sync; the kit section goes in both.
- Role panes (`roles/*.md`) act only on their role file, `CLAUDE.md` and the owner. They skip the load
  check and never write to `.workflow/`; only the session talking with the owner runs `SESSION.md`.
- Paused ops and human review routing are unchanged.
