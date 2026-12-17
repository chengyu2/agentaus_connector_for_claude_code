# Video recipes: ffmpeg, yt-dlp, Whisper

Commands for each step of `SKILL.md`. Replace `in.mov`, times and sizes. Check a recipe's
filters exist first: `ffmpeg -hide_banner -filters | grep -E ' (zscale|scale_vt|drawtext|subtitles|libplacebo) '`.

## Contents

1. Probe
2. Copy, convert, cut
3. Deinterlace
4. Reframe 9:16 and 16:9
5. HDR to SDR
6. Audio: loudness, extraction, stem separation
7. Text, captions and cards as PNG overlays
8. Download and transcribe
9. Multiple takes
10. Checks
11. Stills and images
12. YouTube and Photos

## 1. Probe

```bash
ffprobe -v error -show_entries stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,field_order,pix_fmt,color_transfer,color_primaries,channels,sample_rate:format=duration,bit_rate -of json in.mov
```

- `field_order` `tt`, `bb`, `tb`, `bt` → interlaced (section 3). `progressive` or missing → fine.
- `color_transfer` `smpte2084` (PQ) or `arib-std-b67` (HLG) → HDR (section 5).
- `r_frame_rate` differing from `avg_frame_rate` → variable frame rate (phone footage); add `-fps_mode cfr -r 30` (or the source rate) when re-encoding for an editor.

## 2. Copy, convert, cut

```bash
# Container change only, no quality loss (codecs must suit the container: H.264/HEVC + AAC for .mp4)
ffmpeg -i in.mkv -c copy -movflags +faststart out.mp4

# Exact cut, re-encoded (frame-accurate). -ss/-to before -i seek fast and stay accurate when re-encoding.
ffmpeg -ss 00:01:05.200 -to 00:02:10.000 -i in.mov \
  -c:v libx264 -crf 14 -preset slow -pix_fmt yuv420p \
  -c:a aac -b:a 192k -movflags +faststart cut.mp4

# Join cuts that share codec settings
printf "file '%s'\n" cut1.mp4 cut2.mp4 > list.txt
ffmpeg -f concat -safe 0 -i list.txt -c copy joined.mp4
```

- `-c copy` with `-ss` cuts at keyframes: start may be off by seconds. Re-encode for exact cuts.
- `-crf 14` is visually lossless for a master; use 18-20 for a smaller review copy.
- `-pix_fmt yuv420p` keeps the file playable in QuickTime, browsers and phones.

## 3. Deinterlace

```bash
ffmpeg -i in.mts -vf bwdif=mode=send_frame -c:v libx264 -crf 14 -pix_fmt yuv420p -c:a aac out.mp4
```

Interlaced footage copied as-is shows combing and jitter in QuickTime. `bwdif` (or `yadif`) produces progressive frames; `mode=send_field` doubles the frame rate for smooth motion.

## 4. Reframe 9:16 and 16:9

```bash
# Vertical (9:16) into 16:9 with a blurred fill - keeps the whole frame, no crop
ffmpeg -i vertical.mp4 -filter_complex \
 "[0:v]split[a][b];[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,boxblur=20:2[bg];\
[b]scale=-2:1080[fg];[bg][fg]overlay=(W-w)/2:0,setsar=1" \
 -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a copy wide.mp4

# 16:9 into vertical 9:16 with a blurred fill
ffmpeg -i wide.mp4 -filter_complex \
 "[0:v]split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];\
[b]scale=1080:-2[fg];[bg][fg]overlay=0:(H-h)/2,setsar=1" \
 -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a copy vertical.mp4

# 16:9 into 9:16 by cropping - only when a contact sheet shows the subject stays in the crop
ffmpeg -i wide.mp4 -vf "crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale=1080:1920" -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a copy vertical.mp4
```

## 5. HDR to SDR

```bash
# With zscale (not in every Homebrew build)
ffmpeg -i hdr.mov -vf "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p" \
  -c:v libx264 -crf 16 -c:a copy sdr.mp4

# Without zscale, on macOS: VideoToolbox colour conversion
ffmpeg -hwaccel videotoolbox -hwaccel_output_format videotoolbox_vld -i hdr.mov \
  -vf "scale_vt=color_matrix=bt709:color_primaries=bt709:color_transfer=bt709,hwdownload,format=p010le" \
  -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a copy sdr.mp4
```

Compare one frame of the result with the original on screen; washed-out grey means the conversion did not run.

## 6. Audio

```bash
# Loudness: about -14 LUFS for YouTube, -16 for talks and podcasts
ffmpeg -i in.mp4 -c:v copy -af loudnorm=I=-14:TP=-1.5:LRA=11 -c:a aac -b:a 192k out.mp4

# Measure loudness of a span (noise scoring of takes)
ffmpeg -ss 12.0 -to 15.5 -i take.wav -af ebur128 -f null - 2>&1 | grep -E "I:|LRA:" | tail -2

# 16 kHz mono WAV for transcription
ffmpeg -i in.mp4 -vn -ac 1 -ar 16000 audio.wav

# Separate voice from music/noise (Demucs); MPS fails on Apple Silicon, so force CPU
demucs --two-stems=vocals -d cpu audio.wav      # or PYTORCH_ENABLE_MPS_FALLBACK=1
```

## 7. Text, captions and cards as PNG overlays

Homebrew ffmpeg may lack `drawtext` and `subtitles`. Render text as transparent PNGs and overlay them.

```python
# PIL: one caption PNG the size of the video, text bottom-centre
from PIL import Image, ImageDraw, ImageFont
W, H = 1920, 1080
font = ImageFont.truetype("/path/to/BrandFont-Bold.ttf", 64)   # raises if missing: no silent fallback
img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
text = "Caption text here"
w = d.textlength(text, font=font)
d.text(((W - w) / 2, H - 160), text, font=font, fill="white", stroke_width=4, stroke_fill="black")
img.save("cap_001.png")
```

```bash
# Overlay caption 1 from 2.0 s to 5.5 s
ffmpeg -i in.mp4 -i cap_001.png -filter_complex "[0:v][1:v]overlay=0:0:enable='between(t,2.0,5.5)'" \
  -c:v libx264 -crf 16 -pix_fmt yuv420p -c:a copy captioned.mp4

# Title card from HTML with headless Chrome (web fonts, layout)
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu \
  --window-size=1920,1080 --default-background-color=00000000 --screenshot=card.png file:///abs/path/card.html
```

- Many captions → one PNG per cue, chained `overlay` filters, or build the filter graph in a script.
- Chrome falls back to another font silently. Render one sample word with the brand font and compare it with the brand's own sample before rendering all cards.

## 8. Download and transcribe

```bash
yt-dlp -f "bv*+ba/b" --merge-output-format mp4 -o "%(title)s.%(ext)s" "URL"
yt-dlp --skip-download --write-subs --write-auto-subs --sub-langs en --sub-format vtt "URL"   # 429 → transcribe locally

# Apple Silicon, word timestamps
mlx_whisper audio.wav --model mlx-community/whisper-large-v3-turbo --word-timestamps True --output-format json --output-dir tx
# Elsewhere
whisper audio.wav --model medium --word_timestamps True --output_format json --output_dir tx
```

- A cached MLX model directory may lack tokenizer files and fail to load: delete that model from the Hugging Face cache and let it download again, or pass the full repo name.
- Then save Markdown for Doc Hub: `python3 scripts/transcript_md.py tx/audio.json --title "<title>" --source "<video>"`.

## 9. Multiple takes

1. Transcribe every take with word timestamps (section 8).
2. Split the script (or the best take's transcript) into sentences.
3. For each sentence, find its span in each take: the run of words with the highest `difflib.SequenceMatcher` ratio against the sentence.
4. Score each span: completeness (ratio), loudness steadiness and background noise (`ebur128` on the span, section 6), and a fluff count (repeats, "um").
5. Pick the best take per sentence. Cut points go in the silence between words: the midpoint of the gap between the last word's `end` and the next word's `start`, never inside a word.
6. Cut each segment (section 2) and join; check the joins by listening at each boundary.

## 10. Checks

```bash
# Frame count against duration x frame rate (a mismatch of more than 2 frames means dropped or duplicated frames)
ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=nb_read_frames,avg_frame_rate:format=duration -of default=nw=1 out.mp4

# Audio and video durations should match within a frame
ffprobe -v error -show_entries stream=codec_type,duration -of csv=p=0 out.mp4
```

## 11. Stills and images

```bash
ffmpeg -ss 00:00:42 -i in.mp4 -frames:v 1 -update 1 still.png       # single image needs both flags
cwebp -q 85 still.png -o still.webp                                  # sips cannot write WebP
# no cwebp: ffmpeg -i still.png -c:v libwebp -quality 85 still.webp (if ffmpeg -encoders lists libwebp),
# or Pillow: python3 -c "from PIL import Image; Image.open('still.png').save('still.webp', quality=85)"
ffmpeg -ss 75 -to 85 -i in.mp4 -vf fps=1,scale=480:-2 around_%02d.png   # 1 fps around a moment
```

## 12. YouTube and Photos

- Upload as a **draft** first (private, unpublished): in YouTube Studio through the user's logged-in browser (`chrome-cdp-dom`), or with the YouTube Data API if the user already has credentials. Then set title, description, chapters and thumbnail.
- YouTube cannot replace the video inside an existing upload. A new cut is a new upload; delete or keep the old draft as the user decides.
- Exporting originals from Apple Photos is slow: run the export with `Bash` `run_in_background` and carry on, then check the files arrived.
