<!-- workflow-kit v0.1.0: managed file, overwritten on update. Local changes go in LOCAL.md. -->
# .workflow (workflow kit)

A small, tool-agnostic layer that any coding agent (Claude Code, Codex, Cursor, Copilot, Gemini CLI,
Aider and others) can follow. The repo's agent file points here.

| File | Kind | What it is |
|---|---|---|
| `RULES.md` | kit, overwritten on update | Red lines and working rules, read every session |
| `SESSION.md` | kit, overwritten on update | Start, during and end of a session: load check, re-entry, status |
| `templates/` | kit, overwritten on update | Blank copies of the files below |
| `LOCAL.md` | this repo, never overwritten | Where this repo keeps status, ideas, facts; local exceptions |
| `STATUS.md` | this repo, never overwritten | Where things stand: what moved, the one next step, the date |
| `PARKING_LOT.md` | this repo, never overwritten | Side ideas parked mid-task, one line each |
| `MOVES.md` | this repo, never overwritten | Log of anything moved, renamed or deleted |
| `LEDGER.md` | this repo, never overwritten | Confirmed facts, in wording the owner approved |

A repo that already has one of these (a handoff doc, a kanban board, a decisions record) maps it in
`LOCAL.md` instead, and the kit does not create a second copy.

Update from the central kit: `path/to/workflow-kit/install.sh --update .`
