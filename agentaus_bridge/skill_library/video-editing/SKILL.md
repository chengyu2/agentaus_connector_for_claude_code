---
name: video-editing
description: Cut, convert, reframe, transcribe, caption and review video with ffmpeg, yt-dlp and Whisper, judging what is on screen from frame contact sheets rather than the transcript, and checking every render before handing it over. Use when asked to convert, trim or cut a video, edit a talk, cut a story from footage or several takes, make 16:9 or 9:16 versions, transcribe, add subtitles or captions, upload a draft to YouTube, or check a render.
license: Apache-2.0
metadata:
  source: original, written for the bridge from procedures in past video editing sessions
  adapted-for: agentaus
---

# Video editing with ffmpeg, Whisper and contact sheets

Video work goes wrong quietly: a copied interlaced stream jitters, a crop cuts off the
speaker, a caption font falls back without warning, a transcript says one thing while the
screen shows another. This procedure probes first, looks at frames before deciding, and
checks the output file, not just the exit code.

**There is no API or token limit on this model.** Make contact sheets generously, start
parallel helpers to review different parts of long footage, and run the output checks every
time.

Command recipes for every step are in `references/recipes.md`; open it with `Read` before the
first ffmpeg command.

## When to use

- Convert, trim, join, compress or re-encode a video file.
- Edit a recorded talk, cut a short story from raw footage, pick the best of several takes.
- Make 16:9 and 9:16 versions; HDR to SDR; deinterlace camera footage.
- Download with `yt-dlp`, transcribe with Whisper, add subtitles, captions or title cards.
- Upload a draft to YouTube, or review a render someone else made.
- Not for: still-image editing alone, or audio-only podcasts with no video (use the audio parts of `references/recipes.md` directly).

## Using Doc Hub

- Save every transcript as Markdown with `scripts/transcript_md.py`: it writes `~/.agentaus-bridge/doc-hub/pages/video/<slug>-transcript.md` (or under `$AGENTAUS_DOC_HUB_DIR/pages/`), mode `0600`, one `[hh:mm:ss.s] text` line per segment.
- Save a shot list after looking at contact sheets: `~/.agentaus-bridge/doc-hub/pages/video/<slug>-shots.md` with `Write`, one line per cell, `t=SECONDS - what is on screen`. Later turns can then ask "where does the demo start" without re-rendering.
- Save the edit decision list (segments kept, source file, in and out times, reason) as `<slug>-edl.md` in the same folder.
- Before transcribing again, ask `agentaus_doc_hub` scope `pages` "transcript of `<video title>`": an earlier session may have one.
- Ingest takes many minutes. For files saved this turn use `Grep` on the Markdown (for example `Grep` for a phrase to find its timestamp); Doc Hub serves later turns and helpers. If it says a dataset is not ready, use local tools.
- Tell helpers to query `agentaus_doc_hub` scope `pages` for transcripts and shot lists before opening files one by one.

## Steps

1. **Probe.** Run `ffprobe` (recipe 1) on every input. Write down per file: codecs, resolution, frame rate (constant or variable), `field_order`, `color_transfer`, duration, audio channels.
2. **Decide copy or re-encode.** Container change only → `-c copy`. Exact cuts, filters, interlaced or HDR sources → re-encode with `libx264 -crf 14 -pix_fmt yuv420p`.
3. **Look before deciding.** Run `scripts/contact_sheet.sh <video> <out.png>` and `Read` the PNG. Then make 1 fps frames around each moment the user named (recipe 11). Judge what is on screen from these frames, not from the transcript.
4. **Transcribe when words matter.** Try the platform's captions with `yt-dlp` first; on HTTP 429 or no captions, extract 16 kHz audio and run Whisper locally with word timestamps (recipe 8). Save it with `scripts/transcript_md.py`.
5. **Plan the edit.** Write the edit decision list: for each segment, source file, in, out, and why. For several takes of the same script, follow recipe 9 (align sentences across takes, score noise per sentence, pick segments, cut between words). Show the plan to the user before rendering a long job.
6. **Cut** with `-ss`/`-to` and re-encode (recipe 2). Deinterlace interlaced sources with `bwdif` (recipe 3).
7. **Reframe** for the other aspect ratio with a blurred fill, not a crop (recipe 4). Crop only when a contact sheet shows the subject stays inside the crop for the whole clip.
8. **HDR to SDR** when `color_transfer` is `smpte2084` or `arib-std-b67` and the target is web or social (recipe 5).
9. **Captions, titles and cards**: render them as transparent PNGs with PIL or headless Chrome and overlay them (recipe 7). Burn in or ship an `.srt` as the user asked.
10. **Normalise loudness** (`loudnorm`, recipe 6): about -14 LUFS for YouTube and social, -16 for talks.
11. **Check the output** (recipe 10): frame count against duration × frame rate, audio and video durations match, a contact sheet of the output shows the right shots, captions are on screen at the right times. A zero exit code is not a check.
12. **Deliver or upload.** Give file paths, durations and sizes. For YouTube, upload as a draft, then set metadata and thumbnail (recipe 12).

## Traps

- **Homebrew ffmpeg may lack `drawtext`, `subtitles` and `zscale`.** Check with `ffmpeg -filters`. Render text with PIL or Chrome; for HDR use `scale_vt` with `format=p010le` (recipe 5).
- **Interlaced sources** copied without deinterlacing jitter in QuickTime. Check `field_order` every time.
- **Demucs fails on Apple Silicon's MPS.** Run with `-d cpu` or set `PYTORCH_ENABLE_MPS_FALLBACK=1`.
- **Cached MLX Whisper models may lack tokenizer files.** Remove that model from the cache and let it download again.
- **One image out of ffmpeg** needs `-frames:v 1 -update 1`, or it errors or writes a sequence.
- **`sips` cannot write WebP**, and Homebrew ffmpeg may lack `libwebp`. Use `cwebp`, or Pillow (recipe 11).
- **Silent font fallback.** Chrome and some renderers substitute a font without warning. Render a sample and compare it with the brand font before rendering every card.
- **The transcript is not the picture.** A speaker says "as you can see" over a slide that is not on screen. Judge content from frames.
- **No labels on footage unless asked.** Do not add names, captions, logos or watermarks the user did not request.
- **YouTube cannot swap the video inside an existing draft.** A new cut is a new upload.
- **Exporting from Photos is slow.** Run it with `Bash` `run_in_background` and keep working.

## If this → do that

- `ffprobe` shows `field_order: tt` → deinterlace with `bwdif` while re-encoding; never `-c copy` to the final file.
- User says "make a vertical version" of a 16:9 talk → contact sheet first; speaker centred throughout → crop; otherwise blurred fill.
- User says "cut the bit where they show the dashboard" → contact sheet, then 1 fps frames around the candidates; find the dashboard by eye, then cut by those times.
- `yt-dlp` subtitles return HTTP 429 → stop retrying; transcribe locally.
- Three takes of the same script → recipe 9; give the user the per-sentence choice table before rendering.
- `No such filter: 'drawtext'` → PNG overlays (recipe 7); do not try to install a different ffmpeg without asking.
- Output frame count is short by more than 2 frames → variable frame rate input; re-encode with `-fps_mode cfr -r <rate>` and check again.
- Long footage (over 30 minutes) to review → split it into parts and start one `Agent` helper per part, each making contact sheets and returning a shot list with times.

## Done when

- Every output file exists and passed recipe 10's checks (frame count, durations).
- A contact sheet of each output was looked at and matches the plan.
- Transcripts, shot lists and the edit decision list are saved as Markdown in the Doc Hub pages folder.
- For YouTube, the video is a draft with title, description and thumbnail set, and the user has the link.

## Files

- `references/recipes.md` - ffmpeg, yt-dlp, Whisper, Demucs, PIL and Chrome commands for every step, numbered 1-12 as referenced above. Open it before the first command.
- `scripts/contact_sheet.sh VIDEO OUT.png [SCENE_THRESHOLD]` - scene-change contact sheet (`select='gt(scene,0.25)+eq(n\,0)'`, `-fps_mode vfr`, tiled) plus `OUT.txt` with each cell's time. Environment: `CONTACT_COLS`, `CONTACT_WIDTH`, `CONTACT_MAX`.
- `scripts/transcript_md.py TRANSCRIPT [--title T] [--source S]` - Whisper JSON, `.srt` or `.vtt` to timestamped Markdown in the Doc Hub pages folder (`--stdout` to print only).
