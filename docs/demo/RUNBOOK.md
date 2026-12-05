# Demo runbook: brief to sealed, passported 9:16 Reel (package 8)

> Run every command from the `brand-studio/` folder in your own WSL shell, never inside an agent pane.
> After `./herd` starts, wait until the cockpit shows all 7 agents (none STARTING or MISSING) before `studio demo start`. Starting the missing panes takes about 1 minute per agent.

Source: docs/plans/video-demo-plan.md sections 11, 13, 14 and 16. Section 16 (owner answers) wins over older defaults.
Style: ASD-STE100. Each step is one action.

Run every command from the project root, in your own shell (not in a team pane).
In this file, `studio` means `.venv/bin/python -m studio`. Check any command with `--help`.

## 1. Prerequisites (do all before you record)

1. Make sure that package 7 (video support) is merged.
2. Close Premiere and Photoshop. The demo uses Pillow and ffmpeg only.
3. Make sure that `~/.brand-studio/keys` has `signer.key` and `chain.pem` with mode 0600 (step 2.1 makes them).
4. Make sure that no pane scrollback shows a key, a token or `runs/studio/page.json`.
5. Set OBS to 1920x1080 at 30 fps. Make three scenes: herd cockpit (Windows Terminal), local page (URL bar hidden),
   final reel player. Turn notifications off.
6. Do one rehearsal take that you do not record. Then record.

## 2. Commands, in this order

1. Make or check the signing keys:
   ```
   .venv/bin/python -m studio passport-keys
   ```
   The output is the key directory and the certificate fingerprint. It never shows key material.
   If the keys exist, the command stops with "keys already exist" (exit 2). That is correct: keep the keys.
   Use `--force` only to replace the keys.
2. Make the demo footage (6 abstract clips in DIGITAL palette colours, inventory.json, rights.csv):
   ```
   .venv/bin/python -m studio demo clips
   ```
   Look at `sources/demo/c1.mp4` to `c6.mp4`. A clip that did not change is kept.
3. Start the team. Only you start it:
   ```
   ./herd
   ```
   Wait until the 7 role panes and the studio pane are idle.
4. Set Auto mode, in your own shell:
   ```
   .venv/bin/python -m studio mode auto
   ```
   Do this once. The runner never changes the mode. In Default mode it refuses to start unless you add
   `--allow-pauses`; then each critique waits for your approval on the page.
5. Do a dry run. It sends nothing and writes no task:
   ```
   .venv/bin/python -m studio demo start --dry-run
   ```
   The output starts with `dry_run: would nudge`. Each entry is `TASK:result` (`dry`, `owner`, `busy` or `missing`).
   If a role is `missing`, go back to step 3.
6. Start the demo:
   ```
   .venv/bin/python -m studio demo start
   ```
   Optional flags: `--brief PATH` (default `fixtures/brief_digital_reel.json`), `--pkg ID`
   (default `demo-YYYYMMDD`; it must match `demo-<8 digits>[-suffix]`), `--allow-pauses`, `--dry-run`.
   Exit codes: 0 awaiting_seal, 3 human, stuck, budget, timeout or aborted, 2 refused, 1 error.
7. Watch the progress at any time, in a second shell:
   ```
   .venv/bin/python -m studio demo status
   ```
8. When the runner prints `awaiting_seal: press v in herd: approve T-105 <reason>`, seal the reel (section 3).

### The owner pane

The runner never prompts pane `<workspace>:p1` (the workspace comes from `HERD_WORKSPACE`, default `w3`, so the
default is `w3:p1`). If a role sits on that pane, the runner prints the line. Type that line in that pane yourself.

## 3. Seal the reel (press v)

1. Go to the herd cockpit.
2. Press `v`. The prompt says: `approve ID [reason] or reject ID reason`.
3. Type the task id from the runner output and a short reason, for example:
   ```
   approve T-105 demo ok
   ```
   After a rework, the id is `T-105-r2`.
4. Press Enter. Esc cancels.
5. The seal hook writes the seal record and the passport bundle at `runs/passport/<task id>/`.
   If the passport fails, the seal stays. Rebuild the passport with:
   ```
   .venv/bin/python -m studio passport T-105 --rebuild
   ```
6. Check the seal chain:
   ```
   .venv/bin/python -m studio verify-seals
   ```

## 4. Open the passport and verify the C2PA manifest

The bundle `runs/passport/T-105/` holds `passport.json`, `seal.json`, `verdicts.json`, `contact_sheet.png` and
`signed.mp4` (the reel with the signed C2PA manifest, source type compositeCapture).

1. Read `passport.json`. The `c2pa` block shows `state` and `failure_codes`.
2. Run this snippet:
   ```
   .venv/bin/python - <<'EOF'
   import json
   import c2pa

   bundle = "runs/passport/T-105"
   print(json.load(open(f"{bundle}/passport.json"))["c2pa"])
   with c2pa.Reader(f"{bundle}/signed.mp4") as reader:
       manifest = reader.get_active_manifest()
   for assertion in manifest["assertions"]:
       print(assertion["label"])
   approval = next(a for a in manifest["assertions"] if a["label"] == "org.brand-studio.approval")
   print("seal sha", approval["data"]["seal_sha"])
   EOF
   ```
3. Expect state `Valid` with one failure code only: `signingCredential.untrusted`. This is correct: the dev
   certificate is self-made and is not on a trust list.
4. Compare `seal_sha` with `seal.json` field `sha`. They must be equal.

## 5. Demo script (raw run 20-25 min; edit to about 3:00 by speeding up the waits)

| Edited time | On screen | Who acts |
|---|---|---|
| 0:00-0:15 | Title card. Herd cockpit with 7 idle panes. Local page: mode Auto, budget $0/$10 | owner, voice-over |
| 0:15-0:30 | Owner types `studio demo start` in the studio pane. The step log shows seed T-100 | owner (1 command) |
| 0:30-0:50 | studio-lead writes T-101 and T-102. The cockpit cards change to working | studio-lead |
| 0:50-1:20 | script-generator writes script.json. brand makes the cards (Pillow) at the same time | 2 panes |
| 1:20-1:45 | copywriter writes captions and runs its critique. director writes plan.json from inventory.json | 2 panes |
| 1:45-2:10 | asset-editor runs render.reel (ffmpeg, with the music). brand-critic runs stage 1, stage 2, verdict | 2 panes |
| 2:10-2:25 | If a rework occurs: T-105-r2 goes back to asset-editor. Show the reasons in the log. Keep this part | auto |
| 2:25-2:40 | Passed. Owner presses `v` and types `approve T-105 demo ok`. The seal record shows | owner (1 seal) |
| 2:40-3:00 | Passport page, the C2PA verify output (untrusted dev cert, expected), the final reel full screen | owner |

Owner actions: 3 only (mode auto, demo start, seal). Do not type in a role pane.

## 6. Recording tips

1. Crop the browser URL bar, or use the full-screen window. The page URL carries the access token.
2. Never show `cat` of a key file, of `~/.brand-studio` or of `runs/studio/page.json`.
3. Show only the fingerprint line of `studio passport-keys`.
4. Keep Adobe apps off the screen.
5. After the run, read `/cost` in each pane. Write the pane spend here (it is outside the ledger):
   - Pane spend, recorded take: ____ USD.

## 7. Failure modes and recovery

| Failure | What you see | What to do |
|---|---|---|
| Stuck pane | Task not in done/ after 10 min. One re-nudge, then `stuck` (exit 3) | Look at the pane. Run `studio demo start` again: it resumes, and the seed is skipped when T-100 exists |
| Rework loop | A round 3 fail goes to tasks/human/. Runner stops with `human` | Take over, or seed again with a new `--pkg` |
| Budget hit | Spend plus one judge run is more than $10. Runner stops with `budget` | Raise `budget.package_usd` on the page, or end the run |
| Pause (Default mode, `--allow-pauses`) | Runner says "approve on page"; runs/studio/pending/ is not empty | Approve on the page. The runner waits |
| Paused or Take control | Runner waits. It does not stop | Resume or hand back. If it stays paused past the time limit (40 min), it ends as `timeout` |
| Kill switch | runs/STOP exists, or you pressed `X` then `y` in the cockpit. Runner ends `aborted` | Remove runs/STOP (or resume). Run `studio demo start` again |
| ffmpeg or render error | asset-editor run error | The pane reruns once, then reports to studio-lead. The runner shows `stuck` |
| Pane missing | Runner refuses: "start the team with ./herd" | Run `./herd`. The runner never starts the team |
| Unsafe task | Runner refuses: adobe_touched task, or an input path or output_dir outside the demo folders | Look at the task file. Remove it, then seed again with a new `--pkg` |

## 8. Music credit

Track: "Sonatema - Hidrosfera" (instrumental, no vocals), first 60 s, by Lebrozu, Wikimedia Commons,
https://commons.wikimedia.org/wiki/File:Sonatema_-_Hidrosfera.wav. Licence: CC0 1.0 (public domain).
A credit is not necessary. Optional credit line for the video description:

> Music: "Hidrosfera" by Lebrozu (Wikimedia Commons), CC0.

The licence record is `fixtures/audio/LICENSE.md`.
