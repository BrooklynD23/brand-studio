# Owner decisions log

## 2026-11-24 (grilling round 1, owner answered "yes" to all recommendations)

| # | Decision | Choice |
|---|---|---|
| Q1 | Stage 3 | Approval Seal: owner approves every asset, durable record (asset hash, replay session, verdicts, reason); one click per asset, no batch approval |
| Q2 | Judge second opinion for calibration | Claude plus Codex on the calibration set only, OpenAI API key (B6 passes for API keys) |
| Q3 | Guardrail modes | Block or log per rule in the brand profile; security and people rules are block-only |
| Q4 | Runtime judge sampling | k = 3 samples; any disagreement goes to the human queue |
| Q5 | Owner rating per eval cycle | 10 items |
| Q6 | Improver | Opus improver pane, sees aggregate scores only; owner approves every change; gates and tests are out of its reach |
| Q7 | Week 3 defaults | Keep D1-D5 (docs/plans/week3-plan.md; studio/policy.py and studio/control.py docstrings) |


## 2026-11-24 (grilling round 2)

| # | Decision | Choice |
|---|---|---|
| Q8 | Edit Passport provenance | B and C: JSON bundle + replica viewer + IPTC digital source type, plus a signed C2PA manifest now (a diffusion model will be plugged in later, so generative steps must be labelled) |
| Q9 | Rejection Memory scope | A: non-Adobe assets only (asset + owner reason); proposed rules never auto-apply |
| Q10 | Where the owner approves (Approval Seal) | C: both the local page and the herd cockpit, one shared seal record |
| Q11 | brand-critic pane model on autostart | Claude Opus 5.5 |
| Q12 | AI caption disclosure | B: passport marking only, no visible label by default |

## 2026-11-27 (orchestrator brief, accepted by owner 2026-11-27)

| # | Decision | Choice |
|---|---|---|
| Q13 | C2PA library | c2pa-python 0.39.0 (PyPI, MIT/Apache, manylinux wheels, Python >=3.10); the one new dependency, pinned in requirements-dev.txt |
| Q14 | C2PA signing credential | Self-signed ES256 dev certificate; validators report signingCredential.untrusted (expected). Key and cert in ~/.brand-studio/keys/ (mode 0600), never in the repo, read only by host-side seal code, never visible inside the bwrap sandbox |
| Q15 | C2PA manifest content | Attached at the Approval Seal: c2pa.opened on the original photo ingredient (c2pa.ingredient.v3), then c2pa.edited / c2pa.cropped per replica step (c2pa.color_adjustments is deprecated); digitalSourceType digitalCapture for non-generative edits, trainedAlgorithmicMedia / compositeWithTrainedAlgorithmicMedia for future generative steps; plus the owner's approval |
| Q16 | Judge vendors | Claude Opus primary (same-vendor, logged). Codex backup stays off until the owner turns off ChatGPT training or uses an API key |
## 2026-12-04 (owner answers to the package 7 and 8 questions)

| # | Decision | Choice |
|---|---|---|
| Q17 | Demo footage | Abstract clips generated with ffmpeg in DIGITAL palette colours (owned, no people) |
| Q18 | Demo audio | One instrumental track (no lyrics) under a no-copyright licence (CC0 / public domain), licence recorded with the file |
| Q19 | Mode while recording | Auto mode, approved once by the owner from the owner's own shell before `studio demo start` |
| Q20 | Reel C2PA source type | compositeCapture (layout A: c2pa.created, c2pa.placed per clip, c2pa.edited) |

Sources: docs/plans/novelty-plan.md (D1-D5), docs/eval/EVAL-PLAN.md section 9, docs/plans/week3-plan.md.
