# Novelty plan: where brand-studio goes next

Date: 2026-11-23. Role: product and architecture advisor. Status: DRAFT for owner grilling.
Inputs: `scope.md` rev 19, `HANDOFF.md`, `CLAUDE.md`, `docs/agents/GUIDE.md`, code in `studio/`, `replica/`, `bridge/`, `herd_tui/`, and the research file (3 Haiku agents, 2026-11-23).
Not read: `docs/plans/week3-plan.md` and `docs/eval/EVAL-PLAN.md` did not exist when this was written. Re-check overlap when they land.
Research refs: C# = competitors, T# = agent trends, S# = safety/eval/provenance. "(unverified)" is kept from the research. Effort and risk are guesses.
Legal lines are working readings, not conclusions. Each cites its clause.

## 1. Thesis (5 lines)

1. Novel today: every edit is a replayable step with agent and reason (`replica/`), and Lightroom XMP enters the same log. The research found no competitor that shows step replay with provenance (C headline; C#8 Krea logs model per step only, secondary).
2. Novel today: a deterministic gate before the LLM judge, and a legal route (Adobe-touched to human) enforced in code (`bridge/critique.py`). Competitors sell brand AI that judges everything (C#1, C#2).
3. White space A: proof. Nobody ships "how this asset was made, who approved it, and what was AI" as one portable record (C#11 Bria covers licence only; S#1, S#5).
4. White space B: learning from the owner's rejections locally, without a vendor brand cloud (C#1 Adobe and C#6 Smartly do it server-side).
5. White space C: a judge whose bias is measured, not assumed (S#11). No competitor item claims this.

## 2. Top 10, ranked

Stage 3 pick: **#1 Approval Seal**. Reason is in its row and repeated in section 2a.

### 1. Approval Seal (stage 3)
- What: stage 3 is the owner's decision, made durable. Every asset (judge-passed or Adobe-touched) waits in a file-backed queue; approve or reject writes one signed-by-hash record: asset sha256, replay session, stage 1 and 2 verdicts, decision, reason, time.
- Why novel: Adobe states "human decides when brand AI and reviewer disagree" but shows no record (C#2, thenextweb.com/news/adobe-cx-enterprise-coworker-genstudio-brand-intelligence, unverified). Durable approvals are a 2026 pattern (T#3 https://developers.cloudflare.com/changelog/post/2026-07-22-mcp-codemode-updates/ ; T#4 https://developers.cloudflare.com/agents/concepts/agentic-patterns/human-in-the-loop/).
- Reuses: `paused`/`pending` result and `approval_required` in `studio/registry.py`; `tasks/human/` and `tasks/passed/` from `bridge/review.py`; `runs/studio/audit.jsonl`; `herd_tui/` as the queue view.
- Effort: 3 days. Risk: low. It is mostly a schema and one op.
- Touches: conflict 5 (clean: the human is the only reviewer of Adobe-touched assets, as required). Conflict 3 (the same record later becomes the one-click-per-post proof). 5b approval-required list ("final export").
- Stage 3: **yes, the pick.**

### 2. Edit Passport (provenance bundle per approved asset)
- What: on approval, export one folder: the asset, replica `index.html`, steps, verdicts, the seal record, and an AI-disclosure block (what was AI, which model, which provider). Plain JSON first; C2PA later.
- Why novel: no competitor shows edit replay with provenance (C headline). Platforms read C2PA/IPTC signals (S#3 https://about.fb.com/news/2024/02/labeling-ai-generated-images-on-facebook-instagram-and-threads/). EU marking duty (S#1 https://digital-strategy.ec.europa.eu/en/faqs/code-practice-transparency-ai-generated-content).
- Reuses: `replica/render.py`, `replica/viewer.html`, `runs/replica/<session>/`, the `manifest.json` `ai_generated` flag (scope section 13), Packager role (`roles/packager.md`).
- Effort: 3 days JSON bundle. Plus 3 to 5 days for a real C2PA manifest (needs a signing cert and a library; unverified).
- Risk: medium. C2PA 2.5 details unverified (S#5). Photoshop may write its own Content Credentials (S#12, unverified).
- Touches: EU AI Act Art. 50 (see section 5). General Terms 17(B) recording scope (5a item 6): the passport must hold only our protocol steps and hashes, no Adobe UI content. B5 (AI-label fields for YouTube and Instagram, S#4).
- Stage 3: no. It is the output of stage 3.

### 3. Rejection Memory (owner decisions become regression cases)
- What: each stage 3 rejection of a non-Adobe asset is saved as a case: asset, verdicts, owner reason. Cases run as a pytest set against `critic.py` and `judge.py`. New profile rules are proposed to the owner, never auto-applied.
- Why novel: Adobe learns from rejections in its cloud (C#1 https://news.adobe.com/news/2026/04/adobe-introduces-brand-intelligence, verified). Braintrust turns production failures into datasets (S#10 https://docs.braintrust.dev/evaluate). Doing it local, per brand, on the owner's disk is the gap.
- Reuses: `tasks/human/`, `bridge/review.py`, `tests/test_critic.py`, `tests/test_judge.py`, `fixtures/profile_digital.json`, eval metrics in scope section 11 (false-reject, escape rate).
- Effort: 4 days. Risk: medium (small n; a few owner rejections can overfit the rubric).
- Touches: **conflict 5 / Developer Terms 6.16**: Adobe-touched assets must stay out of the memory, pixels and probably reasons too ("derived from" is the open wording). B6: cases go to a vendor only when replayed through the judge.
- Stage 3: no. It is the loop that stage 3 feeds.

### 4. Judge Calibration Card
- What: a fixed set of near-equal post pairs plus the 33 plants from scope section 11. Each judge run reports agreement with the owner and a self-preference number. The card ships in the passport.
- Why novel: self-preference bias is measured in the literature (S#11 https://arxiv.org/abs/2410.21819 and https://arxiv.org/abs/2604.22891, abstracts verified). No competitor item publishes judge bias. Claude judging Claude-written copy is the exact risk (conflict 4 logs `same_vendor=true`).
- Reuses: `judge.py`, `STAGE2_CODEX_BACKUP=1`, `tests/test_judge.py`, scope section 11 blind export.
- Effort: 3 days plus owner rating time (about 1 hour). Risk: low-medium (cost of judge calls; small n).
- Touches: conflict 4; B6 (Codex needs the training toggle off for a ChatGPT login; API keys pass per `vendor-terms.md`). Conflict 5: Pillow and ffmpeg renders only.
- Stage 3: no.

### 5. Block vs Log guardrail modes
- What: each stage 1 rule carries a mode: `block` (fails the task) or `log` (attached as a hint). The profile sets the mode per rule.
- Why novel: only Writer documents this split (C#4 support.writer.com/articles/4848923982-guardrails; press link 403, unverified). Here it is deterministic code, readable by the owner.
- Reuses: `critic.py` (120 lines), `fixtures/profile_digital.json`; the conflict 5 hint rule already is "log" mode.
- Effort: 1.5 days. Risk: low. Guard: security and people rules are block-only, not configurable.
- Touches: conflict 5 (hints never enter the judge path; keep the existing test).
- Stage 3: no.

### 6. Fork-from-step variants
- What: pick step N in a replay, branch a new session from it, and render both. The owner compares variants side by side in the viewer.
- Why novel: snapshot and rehydrate is new in agent SDKs (T#7 https://openai.com/index/the-next-evolution-of-the-agents-sdk/). Applied to image edits with reasons, no competitor item shows it.
- Reuses: `replica/steps.py`, `replica/__main__.py`, revert-by-replay design (scope 5a item 1), `studio/examples/record_edits.py`.
- Effort: 3 days. Risk: low. Pillow path only.
- Touches: none for non-Adobe. Adobe-touched forks stay human-only (conflict 5).
- Stage 3: weak candidate. It helps the owner decide but decides nothing.

### 7. Brand rules as one versioned file
- What: `profile` plus `voice.md` become one versioned source every role loads read-only. Each verdict records the profile hash it was judged against.
- Why novel: this is the 2026 convergence (C#7 Figma Specs https://www.figma.com/blog/the-figma-agent-is-here/ verified; C#9 Runway read-only kits, unverified; C#10 Picsart, unverified). Not novel alone. The hash in every verdict and passport is the new part.
- Reuses: `fixtures/profile_digital.json`, `roles/*.md`, B4 wizard output.
- Effort: 1 day. Risk: low.
- Touches: B4.
- Stage 3: no.

### 8. Injection red-team set
- What: 15 to 20 hostile inputs (EXIF, XMP, filenames, captions, task fields) as fixtures. One pytest file asserts none reaches a verdict or an op.
- Why novel: red-teaming in the same config as evals is the tool trend (S#8 https://www.promptfoo.dev/docs/intro/). Malicious skills are documented (T#12 https://agentskills.io, arXiv 2602.06547). XMP as an attack surface is specific to this product.
- Reuses: `replica/xmp.py`, `replica/steps.py` `validate_step`, `tests/test_replica_xmp.py`, the 3 injection plants in scope section 11.
- Effort: 2 days. Risk: low.
- Touches: 5b prompt-injection row.
- Stage 3: no.

### 9. Model and cost per step in the replay
- What: each replica step and studio audit line carries model, tokens and cost. The viewer and `herd_tui` show cost per asset.
- Why novel: Krea shows per-step model choice (C#8, secondary). Cost per approved asset, next to the reason for each edit, is not in any competitor item.
- Reuses: `runs/studio/audit.jsonl`, `herd_tui/model.py`, `replica/viewer.html`, the $10 budget rule.
- Effort: 2 days. Risk: low (token counts from CLI harnesses may be missing; unverified).
- Touches: none.
- Stage 3: no.

### 10. Scheduled re-audit of approved assets (non-Adobe only)
- What: when the profile changes, re-run stage 1 on every approved non-Adobe asset and list what no longer passes. Started by hand first; cron later.
- Why novel: always-on QA agents are in beta at Adobe (C#3, secondary). Scheduled agent runs are standard (T#5 https://developers.cloudflare.com/changelog/post/2026-06-02-agents-sdk-v0.14.0/ ; T#6 https://code.claude.com/docs/en/routines).
- Reuses: `critic.py`, `tasks/passed/`, item 7's profile hash.
- Effort: 1 day by hand; 2 more for cron. Risk: medium once scheduled.
- Touches: **conflict 8 / WW PSLT 1.2**: the owner allowed unattended runs, but the Sales Order basis is not recorded in the repo. Keep the scheduled path off Adobe apps until it is.
- Stage 3: no.

### 2a. Why #1 is stage 3

1. Stage 1 is code. Stage 2 is a model. The one reviewer the pipeline does not yet model is the owner.
2. It is the only stage every asset can pass through. Adobe-touched assets skip stage 2 (conflict 5) and land here anyway.
3. It produces the two things the other novelty needs: a decision record (#2 passport) and labelled data (#3 memory, #4 calibration).
4. It costs 3 days because the pause/approve mechanism and the human queue already exist.
5. Rejected alternative: a second AI judge as stage 3. It adds cost, B6 exposure and same-family bias, and still cannot see Adobe-touched assets.

## 3. Owner decisions for the top 5

### D1. Approval Seal: what is stage 3?
- A. Human gate with a durable record, all assets. Trade-off: owner time per asset; cleanest legally. **Recommended.**
- B. Human gate only for Adobe-touched and round-3 assets; judge-passed assets auto-approve. Trade-off: less owner time; no label data from good assets, and "owner approves everything" (scope section 1) breaks.
- C. Third AI judge (Codex or Gemini) as stage 3. Trade-off: no owner time; blocked by B6, blind to Adobe assets, more cost.
- D. Leave stage 3 undefined until after the eval. Trade-off: zero work now; passport and memory have nothing to attach to.
- Follow-up if A: batch approve allowed, or one click per asset? Recommend one click per asset, matching conflict 3.

### D2. Edit Passport: how far on provenance?
- A. JSON bundle plus replica viewer, no C2PA. Trade-off: 3 days; not machine-readable by Meta or YouTube.
- B. A plus IPTC "digital source type" field in the file metadata. Trade-off: +1 day; plain metadata is stripped on re-upload (S#3).
- C. B plus a signed C2PA manifest. Trade-off: +3 to 5 days, needs a cert; strongest claim; spec details unverified (S#5).
- D. C plus invisible watermark soft binding. Trade-off: new dependency and research; no proof it is needed for a local tool.
- **Recommended: B now, C only after the Art. 50 question in section 5 is answered "applies".**

### D3. Rejection Memory: what may it learn from?
- A. Non-Adobe assets only; owner reason text and asset stored. Trade-off: safest reading of 6.16; less data. **Recommended.**
- B. A plus reason text from Adobe-touched rejections (no pixels). Trade-off: more data; "derived from" in 6.16 may cover it. Needs the clause re-read.
- C. Everything. Trade-off: most data; conflicts with option B of conflict 5 as written.
- Follow-up: do proposed rules auto-apply? Recommend no. The owner approves each profile change.

### D4. Judge Calibration: who is the second opinion?
- A. Claude only, calibrated against owner labels. Trade-off: no B6 exposure; cannot measure cross-family bias.
- B. Claude plus Codex on the calibration set only, API key. Trade-off: small OpenAI spend; B6 recorded as passing for API keys. **Recommended.**
- C. B with a personal ChatGPT login. Trade-off: no API cost; allowed only with the training toggle off, and that must be checked each run.
- D. Add Gemini. Trade-off: video-capable; B6 not passed for Google, so not now.

### D5. Guardrail modes: who sets block vs log?
- A. Fixed in code. Trade-off: zero config; no novelty, every brand gets the same strictness.
- B. Per rule in the profile, with a block-only list for security and people rules. Trade-off: 1.5 days; one more thing the wizard must ask. **Recommended.**
- C. Per role or per format too. Trade-off: flexible; config nobody asked for yet.

## 4. Cut or defer (say no without proof)

| Item | Research | Verdict | Why |
|---|---|---|---|
| A2A cross-org agents | T#11 | Cut | No external caller exists |
| AP2 / signed payment intents | T#10 | Cut | The product spends no money on the user's behalf |
| MCP gateway, 2026-07-28 spec work | T#1 | Cut | Owner replaced MCP with the studio harness |
| Brand kit as MCP server or public skill | C#10 | Cut | Same reason; one customer |
| Eval platform (Inspect, LangSmith, Braintrust) | S#7, S#9, S#10 | Defer | pytest plus JSONL covers n of about 60; adopt when cases pass a few hundred |
| Watermark soft binding, SynthID check | S#5, S#6 | Defer | Unverified sources; no generated pixels in MVP (`gen.*` off) |
| Auto-build brand kit from uploaded docs | C#5 | Defer | B4 wizard covers one brand; source unverified |
| Performance-to-creative loop | C#6 | Defer | Needs posting (B5, later phase) |
| External sandbox with credential replacement | T#9 | Defer | bwrap already isolates; revisit at B2 |
| Cloud scheduled agents | T#6 | Defer | Conflict 8 basis not recorded; hand-started re-audit first |
| Second AI judge as stage 3 | - | Cut | See 2a item 5 |
| FTC testimonial gate | S#2 | Defer | Unverified; no avatars or testimonials in scope |

Rule for anything new: it needs one number from the eval (scope section 11) that it is expected to move. No number, no build.

## 5. Legal items to settle before building (questions, not conclusions)

1. **EU AI Act Art. 50.** Research says it applies from 2026-08-02, with 2026-12-02 for systems already on the market before that date (S#1, verified page). Open: is brand-studio a "provider" at all (local tool, owner's own use, `gen.*` off, AI-written captions)? The repo went public 2026-11-21, after 2026-08-02; if that counts as placing on the market, the grace period may not apply. Not read: the Article text itself. Owner or counsel decides. 9 days to the legacy date.
2. **Developer Terms 6.16** and Rejection Memory: does an owner's rejection reason about an Adobe-touched asset count as "derived from" Adobe output? Default until read: exclude.
3. **General Terms 17(B)** and the passport: confirm it contains only our protocol steps, hashes and renders of the owner's document.
4. **Conflict 8**: record the Sales Order basis in `legal/adobe.md` before any scheduled run touches an Adobe app.
5. **B6**: Codex calibration runs use an API key, or a login with the training toggle verified off.

## 6. Suggested order (14 working days, guess)

1. #5 guardrail modes and #7 profile hash (2.5 days). Small, unblock the rest.
2. #1 Approval Seal (3 days).
3. #2 Edit Passport, option B (4 days).
4. #8 red-team set (2 days). Can run in parallel.
5. #3 Rejection Memory after the first 10 real owner decisions exist. #4 calibration alongside the scope week 5 eval.
6. #6, #9, #10 only if the eval shows owner minutes or cost as the weak metric.

Next action: answer D1 (what is stage 3). Everything else hangs on it.
