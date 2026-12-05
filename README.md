# brand-studio

**Danny Tran · A5 · Prompt Engineering**

brand-studio turns one brand brief into a finished, on-brand 9:16 Reel. A team of 7 Claude agents does the work. Code gates and a sampled AI judge check every asset. The human owner approves every asset, and each approved asset ships with a signed C2PA provenance record.

## What the project set out to do

1. Turn one brand brief into a finished, on-brand 9:16 Reel with a team of 7 Claude agents.
2. Steer each agent with prompt engineering: a role prompt, untrusted input kept as quoted data, and schema-bound output.
3. Gate every asset: deterministic brand rules first, then a Claude judge sampled 3 times.
4. Keep the human in charge: the owner seals each asset, and it ships with a signed C2PA record.

## How it works

```
owner ── ./demo ── demo runner ── studio-lead
                                   ├── script-generator ── copywriter (captions)
                                   │                   └── director (shot list)
                                   └── brand (title, lower third, end cards)
                                                         asset-editor (render.reel)
                                                         brand-critic (critique.run)
owner seal (approve-asset or key v in ./herd) ── passport + signed C2PA
```

| Stage | What runs | Where |
|---|---|---|
| Agents | 7 Claude Code panes in a herdr workspace, one role file each | `roles/*.md`, `team/launch.sh` |
| Tool surface | Agents act only through studio scripts (`def main(api)`) run in a bwrap sandbox; the host runs every op | `studio/`, `docs/agents/GUIDE.md` |
| Stage 1 | Deterministic brand rules (size, palette, tone, banned facts, consent, video duration, fps, audio, Adobe marker), block or log per rule | `critic.py` |
| Stage 2 | Claude judge, up to 3 samples, 2 agreeing samples to pass, any split goes to the human queue; video is judged on a metadata-free 6-frame contact sheet | `judge.py`, `bridge/critique.py` |
| Stage 3 | Approval Seal: one owner click per asset, hash-linked record | `studio/seal.py` |
| Provenance | Edit Passport bundle and a signed C2PA manifest (`c2pa.created`, `c2pa.placed` per clip and card, `c2pa.edited`, owner approval) | `studio/passport.py`, `studio/c2pa_sign.py` |
| Cockpit | Terminal view of every agent | `./herd`, `herd_tui/` |

## Quick start (video demo)

Requirements: Windows with WSL2 (Ubuntu), Python 3.12, `ffmpeg`, `bwrap`, `jq`, the `claude` CLI (signed in), and `herdr`.

Run every command from the `brand-studio/` folder in your own WSL shell, never inside an agent pane.

1. Install the Python dependencies:
   ```
   python3 -m venv .venv && .venv/bin/python -m pip install -r requirements-dev.txt
   ```
2. Create your signing key (stored in `~/.brand-studio/keys/`, never in the repo):
   ```
   .venv/bin/python -m studio passport-keys
   ```
3. Approve Auto mode once, yourself:
   ```
   .venv/bin/python -m studio mode auto
   ```
4. Start the team and the demo:
   ```
   ./demo
   ```
   `./demo` starts any missing agents, waits until all 7 are ready, and runs or resumes the demo. It never changes the mode and never seals.
5. When it prints `awaiting_seal`, seal the reel yourself:
   ```
   .venv/bin/python -m studio approve-asset T-105 --reason "on brand, ready to post"
   ```
6. Find the results:
   - the reel: `runs/demo/<pkg>/reel.mp4`
   - the passport and the signed reel: `runs/passport/T-105/`
7. Optional: render the showcase video of the run from its step log:
   ```
   .venv/bin/python tools/showcase/make_showcase.py
   ```

The full owner runbook, with the demo script and recovery steps, is in [docs/demo/RUNBOOK.md](docs/demo/RUNBOOK.md).

The demo runs on your Claude subscription when the `claude` CLI is signed in with claude.ai and `ANTHROPIC_API_KEY` is not set. A full run uses all 7 agents and the judge, so start with a fresh usage window.

## Prompt engineering in this project

| Technique | Where |
|---|---|
| Role prompting: one role file per agent, appended to the system prompt | `roles/*.md` |
| Instruction hierarchy: role file, then `CLAUDE.md`, then the owner; untrusted text is data | `CLAUDE.md` |
| Data versus instruction separation: untrusted input goes into an escaped `<data>` JSON block | `judge.build_prompt` |
| Structured output with JSON Schema for every verdict | `judge.VERDICT_SCHEMA` |
| Self-consistency: the judge is sampled up to 3 times with identical prompts | `judge.py` |
| Code first, model second: deterministic gates before any model call | `critic.py` |
| Least-privilege tool surface: a typed studio API instead of open tools | `studio/registry.py` |
| Red-teaming: 20 hostile inputs (EXIF, XMP, filenames, captions, task fields) must not change any route, verdict or op | `tests/test_redteam.py` |

The full write-up is in [docs/agents/PROMPT-ENGINEERING.md](docs/agents/PROMPT-ENGINEERING.md).

## Safety rules built in

- Adobe-touched assets never reach a model or vendor. They go to human review only, and their passports are never signed.
- Owner-only commands (mode, seal, passport, memory, rules, calibrate, demo) refuse to run inside an agent pane.
- Signing keys and the reel HMAC key live in `~/.brand-studio/keys/` (mode 0600) and are never visible inside the sandbox.
- A kill switch stops every op: `.venv/bin/python -m studio abort`, or press `X` then `y` in `./herd`. Resume with `.venv/bin/python -m studio resume`.

## Tests

```
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

The suite uses fake `claude`, `codex` and `herdr` binaries and never calls a real model. It runs real `bwrap`, `ffmpeg` and C2PA signing. One test is skipped until the rejection memory has cases.

## Documentation

| Document | Content |
|---|---|
| [docs/herd-technical-manual.pdf](docs/herd-technical-manual.pdf) | Technical manual (source: [docs/manual/herd-technical-manual.html](docs/manual/herd-technical-manual.html)) |
| [docs/plans/decisions.md](docs/plans/decisions.md) | Owner decisions Q1 to Q20 |
| [docs/plans/](docs/plans/) | Plans for each work package |
| [docs/eval/EVAL-PLAN.md](docs/eval/EVAL-PLAN.md) | Evaluation and alignment plan |
| [docs/mvp-scope/scope.md](docs/mvp-scope/scope.md) | MVP scope and legal conflicts |

## Known risks

- Agent panes run as the owner's OS user. A pane can unset `STUDIO_ROLE`; deny rules match command text only. Per-pane tokens are the planned fix.
- The seal chain hash has no secret key. Signing the chain head is the planned fix.
- The C2PA certificate is a self-signed development certificate, so validators report `signingCredential.untrusted`.
- `./herd` splits every agent pane off the owner's pane, so each pane is very narrow.

## Credits

Demo music: "Hidrosfera" by Lebrozu, CC0 1.0 (Wikimedia Commons). Licence record: [fixtures/audio/LICENSE.md](fixtures/audio/LICENSE.md).
