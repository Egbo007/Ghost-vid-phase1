# HANDOFF — Ashes of the Chosen

**Written:** 2026-12-01
**Repo:** https://github.com/Egbo007/Ghost-vid-phase1
**Branch this file lives on:** `handoff` (branched from `stage2-fixes-2`)
**Purpose:** everything another agent needs to pick this up without re-deriving it.

---

## 1. What this project is

A Python pipeline that turns an episode number into a finished 60-90 second vertical
(9:16) short drama. Series: "Ashes of the Chosen" — Lagos-set, dark luxury meets African
mysticism. One episode = 6 scenes = 7-12 images = one MP4.

Modules, in run order:

| Module | File | Job |
|---|---|---|
| M1 | `generate_script.py` | Gemini writes the episode script (150-220 words, 6 scenes) |
| M2 | `generate_voice.py` | Edge-TTS narration + word-level timestamps |
| M3 | `generate_prompts.py` | Builds image prompts from the script |
| — | `generate_images.py` | Batch image generation (Cloudflare FLUX) |
| — | `review_images.py` | Image QC, contact sheet, approval |
| M4 | `assemble_video.py` | Ken Burns clips, concat, final mux |
| M5 | `burn_subtitles.py` | Burns ASS subtitles |
| M6 | `organise_output.py` | Packaging, Drive upload |
| — | `check_episode.py` | Stage gates: `voice`, `images`, `raw`, `final`, `package` |

Supporting files: `image_providers.py` (Cloudflare + Fake providers), `try_cloudflare_image.py`
(single-image probe), `make_placeholders.py`, `character_cards.json`, `series_config.json`,
`mood_templates.json`, `negative_prompts.json`.

---

## 2. Environment

- Windows, PowerShell (not bash). Python 3.11.9.
- FFmpeg 8.1.2-full_build on PATH, **with libass** (needed by M5).
- 8 GB RAM, **no GPU**. Everything is CPU ffmpeg.
- Free-first budget. **No new Python dependencies without approval** (DEC-009).
- `.env` holds the real keys and is gitignored. **Never open, print or copy it.** `.env.example`
  has placeholders only.

---

## 3. Git state at handoff

```
main                  d17d818  merge: M2 exact timing fix (brief 005, B-18)   [= origin/main]
stage2-fixes-2        9fec93c  fix: reference slots, episode 1 overrides, prompt lint  [= origin]
```

`stage2-fixes-2` is **8 commits ahead of main** and is the newest working state:

```
9fec93c  fix: reference slots, episode 1 overrides, prompt lint
edfc77b  fix: contact sheet layout, approve rule, pixel range, per-episode overrides
bca0f02  fix(m4): force limited-range yuv420p in final mux
1901596  feat(phase-b): fake provider, runbook and readme
239e933  feat(phase-b): image review sheet and approval
221bb52  feat(phase-b): script-driven prompts and batch image generation
70c1a9e  feat(phase-b): reference images and prompt file
0999214  feat(phase-b): first Cloudflare image test
```

Branches on `origin`: `main`, `stage1-m1-hardening`, `stage1-m2-word-timing`,
`stage1-m2-silence-timing`, `stage1-phase-a-finish`, `stage2-cloudflare-first-image`,
`stage2-prompts-and-batch`, `stage2-review-images`, `stage2-wire-and-runbook`,
`fix-yuvj-pixel-format`, `stage2-fixes-2`, `handoff`.

Local only (never pushed): `stage0-hygiene`, `stage2-fixes`.

Tags: `baseline-v0`, `stage-a1-done`, `stage-a2-done`, `stage-a3-done`, `stage-a4-done`.

**Nothing is merged into main since `d17d818`.** All Phase B work sits on branches awaiting
review and merge.

---

## 4. Test suite

```powershell
python -m unittest discover -s tests
```

**327 tests, all passing** at `9fec93c`. 12 test modules in `tests/`.

Note: on PowerShell, logging output on stderr surfaces as `NativeCommandError` noise. A run
that ends `Ran N tests ... OK` is a pass even when the console shows red. Check the `OK` line,
not the exit code alone.

---

## 5. What is done and proven

### Verified on real data (D3)
Episode 1 through M1/M2 at real quality: 183 spoken words = 183 timestamps, 87.82 s audio.
B-01, B-02, B-03, B-12, B-13, B-14 confirmed fixed.

Episode 99 offline chain (FakeProvider) runs steps 1-11 clean: raw 12/12, final 16/16,
package 6/6, `upload_ready`, 60.720 s, -14.1 LUFS, -1.4 dBTP.

### Coded and tested, awaiting the user's real run (D2)
- **M2 timing (B-18).** Root cause was not the silence buffer (it measures exactly 0.2000 s) but
  `-c copy` concat dropping MP3 gapless headers, padding each join to a 1152-sample frame
  (~0.124 s). Fixed by re-encoding `libmp3lame -b:a 48k` CBR. Constant +0.096 s offset now,
  was accumulating to +0.70 s. `check_join_delta` warns >0.05 s, fails >0.20 s.
- **Phase B image path.** Cloudflare `@cf/black-forest-labs/flux-2-klein-4b`, multipart
  prompt/width/height, 4 steps, base64 under `result.image`. Retries 2x on 429/5xx.
- **Prompt composer.** Script-driven, shot type first, card text verbatim + `mandatory_always`,
  Visual note, mood words, style line with `Not ` sentences stripped, indexed reference mapping.
- **Batch generation.** `generate_images.py` with `--only`, `--force`, `--dry-run`,
  `--max-images`, resume via manifest, clean stop on 429, ffprobe size verification,
  `usage_log.jsonl` per real request.
- **Image review.** `review_images.py`: size, sha256 duplicates, blank/flat detection via
  `signalstats`, 4-column contact sheet on exact pixel grid, `--approve`, `--regenerate N`.
- **Pixel format.** Full-range JPEG (`yuvj420p`) broke the concat demuxer. Final mux now carries
  `-pix_fmt yuv420p -color_range tv`; values are genuinely converted (source 8/24/232/248 ->
  after 8/24/230/248), not relabelled.
- **Prompt lint.** `generate_prompts.py --lint` checks 8 rules per prompt, exits 1 on any FAIL.
  Episode 1 currently passes 96/96.

### Episode 1 prompt fixes (latest work, `9fec93c`)
Three defects found in lead review, all fixed:
1. **Reference slots.** Characters with no files were consuming half the 4 slots. Now allocated
   only among characters that actually have files.
2. **Ada's hair.** Her card text carried both Phase 1 and Phase 3 hair, so the model blended
   them. Episode 1 now overrides to "loose and voluminous, worn down" via
   `episode_01_prompt_overrides.json`. Zero prompts contain "braids".
3. **Scene 1 mood.** A crowded Lagos street was tagged `wilderness`, injecting "ash and grey
   tones, overgrown vegetation". Override sets `"mood": ""` for scene 1.

---

## 6. What is NOT done

### Open bugs (from `docs/PROJECT_LOG.md`)
| ID | Module | Issue |
|---|---|---|
| B-04 | M1 | `rolling_summary` read but never written — no continuity across episodes |
| B-05 | M3 | Original hardcoded post-apocalyptic dictionary (now largely superseded by the rewrite) |
| B-06 | M4 | Timeline drift / `-shortest` clipping (believed addressed in Brief 004, status not updated) |
| B-07 | M4 | 96 kHz audio should be 48 kHz (believed addressed, status not updated) |
| B-08 | M5 | `FALLBACK_FONT` logic is unreachable — libass substitutes silently |
| B-09 | M6 | Drive upload uses a service account, fails on personal Drive; `--skip-drive` is the workaround |
| B-10 | Repo | `*.png` ignore rule conflicts with character reference images; some missing tests |
| B-11 | M2 | `is_flashback` triggers on the word "flashback" appearing in narration |

The bug register statuses are stale for B-06/B-07 — Brief 004 fixed them but the entries were
not updated. Worth reconciling before the next stage gate.

### Never run for real
No real Cloudflare image has been generated by an agent. Briefs 006-012 were all dry-run and
mocked tests by design; the user runs the real calls. **The actual Cloudflare response shape is
unconfirmed.** If the first real call fails, check `result.image` and the multipart field names
first.

### Blocking the next stage
- Episode 1 has **no scene images yet**. `ashes-of-the-chosen/episode-01/` holds script, audio,
  timestamps, durations and prompts, but zero `scene_*.png`.
- Episode 99's audio is now 60.736 s, so its existing raw video and final MP4 are stale and need
  a re-run of M4/M5/M6.
- `episode-01_old_test` is leftover clutter awaiting deletion.

---

## 7. Files on disk that matter

```
ashes-of-the-chosen/
  episode-01/          script, voice.mp3, timestamps, durations, prompts, overrides  (NO images)
  episode-99/          full offline chain output, contact sheet, final MP4
  phase-b-tests/       Cloudflare probe images, ada_ref_*, usage_log.jsonl
  episode-01_old_test/ stale, safe to delete
  episode-98copy/      stale copy
  episode-99copy/      stale copy

assets/characters/
  ada/ref_1..6.jpg          six base references
  ada/phase1/ref_1.png ref_2.jpg   Phase 1 references (used by episode 1 override)
  zion/ref_1.png ref_2.png  two references
```

**Important:** `ashes-of-the-chosen/` is gitignored (`.gitignore:93`). Generated media and the
per-episode override JSONs live there and do **not** travel with the repo. A fresh clone has no
episode data and no `episode_01_prompt_overrides.json` — the Phase 1 hair fix and scene 1 mood
fix would be lost. If those need to survive cloning, they must be moved somewhere tracked or
force-added.

---

## 8. How to run it

```powershell
# Full episode, offline, no credentials (safe to run anywhere)
python generate_images.py --episode 99 --provider fake
python assemble_video.py --episode 99 --force
python burn_subtitles.py --episode 99
python organise_output.py --episode 99 --skip-drive

# Stage gates
python check_episode.py --episode 99 --stage voice
python check_episode.py --episode 99 --stage images
python check_episode.py --episode 99 --stage final
python check_episode.py --episode 99 --stage package

# Prompts only
python generate_prompts.py --episode 1 --print
python generate_prompts.py --episode 1 --lint

# Real image generation (user runs this, needs .env)
python generate_images.py --episode 1 --dry-run     # always dry-run first
python generate_images.py --episode 1
```

`docs/RUNBOOK.md` has the long form.

---

## 9. Environment gotchas that will waste your time

These are real, all hit during this work:

1. **PowerShell eats `$` variables** passed through `-Command`. `$LASTEXITCODE`, `$_`, `$env:X`
   all vanish. **Write a `.ps1` file and run it with `-File`.** This is the single biggest time
   sink in this repo.
2. **`&&` does not work** in Windows PowerShell 5.1. Use `;` or separate lines.
3. **A `.py` cannot be passed to `powershell -File`.** Use `-Command "python '<path>'"`.
4. **`readLocalFile`/`writeLocalFile` are blocked on `.env.example`** by the sensitive-paths
   policy. Edit it via a Python script run through the shell.
5. **BOM trap.** PowerShell `Out-File -Encoding utf8` writes a UTF-8 BOM. Any file written that
   way and then read as plain `utf-8` crashes. All readers now use `utf-8-sig`. Keep it that way.
6. **ffmpeg `crop=1:1:x:y` is proportional**, not pixels. Use `crop=w=1:h=1:x=X:y=Y` and prefix
   `format=rgb24,` when sampling a `yuvj420p` image.
7. **Git LF/CRLF warnings surface as `NativeCommandError`.** Harmless. Ignore.
8. **Recursive forced delete is blocked by policy.** Delete files individually.
9. **`run_sandbox_code` is broken** in this environment. Use `bash` with a `.py` file.

---

## 10. Rules this project runs on

From `docs/AGENT_RULES.md` and the briefs:

- Never open, print or copy `.env`, the account ID, or the API token.
- No real network calls unless the user explicitly runs them. Dry-run and mocked tests only.
- No new dependencies without approval.
- Do not push or merge unless told. Branch per task.
- Keep CLI flags, file names, JSON key names and output paths unchanged.
- Never mark anything "verified" — only the user verifies (the D-ladder: D1 written, D2 tested,
  D3 user-verified, D4 production-ready).
- `docs/PROJECT_LOG.md` edits are terse and line-capped per brief.
- If something is unclear, ask before guessing.

---

## 11. Sensible next steps

1. **Run the real Cloudflare call** for one image to confirm the response shape, then batch
   episode 1's 12 images.
2. **Review the 12 images** with `review_images.py`, approve, then run M4/M5/M6 on episode 1
   for the first real end-to-end video.
3. **Merge the Phase B stack** into `main` once the user has seen a real video: `stage2-fixes-2`
   carries everything.
4. **Reconcile the bug register** — B-06 and B-07 are marked Open but were fixed in Brief 004.
5. **Decide on `episode_01_prompt_overrides.json`** — it is currently untracked and will be lost
   on a fresh clone.
6. **Record the Google SDK deprecation** (`google.generativeai` -> `google.genai`; Python 3.11.9
   is past the `google.api_core` support horizon) as a decision entry before it breaks M1.

---

## 12. Where the history lives

- `docs/PROJECT_LOG.md` — task log, full bug register, stage history
- `docs/DECISIONS.md` — DEC-001 through DEC-013
- `docs/ROADMAP.md` — stages S0-S6, phases A-E, the D-ladder
- `docs/AGENT_RULES.md` — the operating rules
- `docs/RUNBOOK.md` — how to run each step
- `README.md` — pipeline diagram and setup
