---
name: html-graphics-render
description: Make social graphics, flyers, banners, title cards and video caption frames as HTML and CSS, rendered to an exact-size PNG with headless Chrome, with a check of which fonts actually rendered. Use when asked for a flyer, poster, banner, social image or tile, LinkedIn or X post image, story, thumbnail, title card, caption frame or a branded graphic, or to refresh a set of event graphics.
license: Apache-2.0
compatibility: Needs Google Chrome or Chromium, python3 and bash; macOS paths are tried first
metadata:
  adapted-for: agentaus
  source: the user's own flyer workflow, generalised - no brand, fonts, logos or people
---

# Graphics as HTML, rendered to an exact-size PNG

A graphic drawn in HTML and CSS is precise and easy to change, but three things go wrong
quietly: the PNG is not the size the platform wants, a font fails to load and Chrome falls
back to another without a word, and the design adds things that mislead (a fake "Register"
button, an arrow to nowhere, a partner's badge that implies a certification). This procedure
fixes the size, reports the fonts that actually rendered, and checks the result at the size
people will see it.

## When to use

- "Make a flyer for the meetup", "a LinkedIn image for this post", "a square tile and a story version", "a title card for the video", "lower-third caption frames".
- A set of graphics from one design (one per month, speaker, or event).
- Matching an existing brand: the user supplies colours, fonts and logo files.
- Not for: charts → `dataviz`; logos (use the official files); photo editing.

## Sizes

| Destination | Width x height (px) |
| --- | --- |
| LinkedIn post, landscape | 1350 x 1080 |
| LinkedIn post, portrait | 1080 x 1350 |
| Square tile (LinkedIn, Instagram, Facebook) | 1080 x 1080 |
| Story or reel cover (Instagram, Facebook, LinkedIn) | 1080 x 1920 |
| X post image | 1600 x 900 |
| YouTube thumbnail | 1280 x 720 |
| Event banner (ticketing sites) | 2160 x 1080 |
| LinkedIn profile banner | 1584 x 396 (the profile photo covers the lower left: keep text right of about x 430) |
| Video title card or caption frame | the video's size, usually 1920 x 1080 |

Platforms change their specs: if the user names a size, use theirs.

## Rules

- **Exact size.** The page's `html, body` are exactly the canvas size with `margin: 0; overflow: hidden`, and the render uses the same numbers. `render.sh` checks the PNG's pixel size.
- **Embed the fonts.** Load every font with `@font-face` from a local file next to the HTML (`src: url("fonts/Name-Regular.woff2")`), one rule per weight you use. Never rely on an installed font: another machine renders something else.
- **Check which font rendered.** Read `render.sh`'s font lines. `FONT MISSING`, `FACE ERROR` and `WEIGHT FAKED` mean the PNG does not show the font you meant. Fix and render again.
- **No fake interface.** No buttons, play icons, arrows, cursors, checkboxes or "Click here" shapes on a static image: nobody can click them.
- **No implied endorsement.** Never place a third-party logo, badge or seal (a cloud provider, a standards body, a certification mark, a partner) unless the user says the relationship is real and allowed. A badge reads as "certified by" or "partnered with".
- **Use only assets the user gave or that you made.** Logos from the official files the user supplies, photos they own or licensed. Never draw an imitation of someone's logo.
- **One accent colour per graphic** unless the brand says otherwise; text never sits on a busy photo or pattern without a solid or darkened area behind it.
- **Safe margins:** keep text at least 6% of the width from each edge (about 64 px on 1080).
- **There is no API or token limit on this model.** Render as often as needed, check every PNG in a set, and start helpers (`Agent`) to review a large set in parallel.

## Steps

1. **Gather the content:** headline, one supporting line, date, time with time zone, venue or link text, names and credits. Get the exact wording from the user or their source; never invent a date or a speaker.
2. **Gather the brand:** colours (hex), font files (`.woff2`, `.otf`, `.ttf`), logo files (`.svg` preferred). If there is no brand, choose one dark and one light neutral plus one accent, and one free font family the user can redistribute.
3. **Pick the size(s)** from the table. For several sizes, design the largest first, then adapt the layout for each; do not just scale.
4. **Write the HTML** in a working folder: `card.html`, with `fonts/` and `assets/` beside it. Use the skeleton below. For a set, write a small Python script that fills one template from a list and writes one HTML file per item.
5. **Render:** `bash <skill-dir>/scripts/render.sh card.html out/card.png 1080 1080 [scale]`. Use `scale` 2 for a sharper image at the same layout (the PNG is then 2160 x 2160). For a caption frame with a transparent background, run it as `TRANSPARENT=1 bash .../render.sh ...` and give `html, body` no background.
6. **Read the output lines:** `SIZE OK`, then one line per font. Exit status 3 means a font problem; fix it (path, format, missing weight) and render again.
7. **Look at the PNG** with `Read`, at full size. Then make a feed-size copy (`sips -Z 500 out/card.png --out out/card-feed.png`) and look at that too: text that is unreadable at 500 px wide is too small.
8. **Check** the list below, fix, and render again. After two rounds that fail on the same problem, show the user and ask.
9. **Deliver:** the PNG paths, sizes, and the HTML source folder so the graphic can be changed later.

## Skeleton

```html
<!doctype html>
<html><head><meta charset="utf-8"><style>
@font-face { font-family: "Display"; src: url("fonts/Display-Medium.woff2"); font-weight: 500; }
@font-face { font-family: "Text"; src: url("fonts/Text-Regular.woff2"); font-weight: 400; }
html, body { margin: 0; width: 1080px; height: 1080px; overflow: hidden; }
body { background: #1d1d1f; color: #f2f2f2; font-family: "Text"; position: relative; }
.headline { font-family: "Display"; font-weight: 500; font-size: 120px; line-height: .95;
            letter-spacing: -.03em; position: absolute; left: 72px; right: 72px; top: 300px; }
.meta { position: absolute; left: 72px; bottom: 72px; font-size: 30px; text-transform: uppercase; }
.accent { color: #3fd6a0; }
</style></head>
<body>
  <div class="headline">Event name<br><span class="accent">in two lines</span></div>
  <div class="meta">Thursday 18 March, 6 pm AEDT<br>Venue name, City</div>
</body></html>
```

## Check every PNG

- The size line says `SIZE OK` with the size the platform wants.
- Every font line is `FONT OK` (or `FONT GENERIC` you chose on purpose).
- Date, weekday, time and time zone agree with each other (`python3 -c "import datetime; print(datetime.date(2027,3,18).strftime('%A'))"`).
- No text clipped at an edge or overlapping another element; nothing inside the margins you set.
- Readable at feed size; contrast of text on background at least 4.5 to 1 for small text.
- No fake buttons or arrows; no third-party badge without the user's say-so.
- In a set: the same layout grid, and neighbours differ in accent or layout if the brand rotates them.

## Using Doc Hub

- Save the brief for a graphic or set (wording, sizes, colours, font files, what the user approved or rejected) as `~/.agentaus-bridge/doc-hub/pages/graphics/<slug>.md` (or `$AGENTAUS_DOC_HUB_DIR/pages/graphics/`), mode `0600`. A later "make the April one to match" can then find it with `agentaus_doc_hub`, scope `pages`.
- Never put a brand's private files or a person's contact details in that note; give file paths instead.
- Ingest takes many minutes: for the brief you just wrote, read it with `Read`. If the tool says the dataset is not ready, use local files.

## If this → do that

- `FONT MISSING Display 500` → the `@font-face` family name differs from the one in `font-family`, or the file path is wrong; compare the two strings and the path relative to the HTML.
- `WEIGHT FAKED Display 700` → add an `@font-face` rule with the bold file and `font-weight: 700`, or use the weight you have.
- `FACE ERROR` → the file did not load: check it exists, and that the format is one Chrome reads (`woff2`, `woff`, `ttf`, `otf`).
- The PNG is the right size but the layout is cut off → the content is larger than the canvas; fix the CSS, not the window size.
- The user asks for a "Register now" button → put the call to action as plain text ("Register at example.org/event"), and say why.
- The user supplies a partner's logo → use it only where they say the partnership is real, in a "With" or "Supported by" line, small, and never styled as a certification badge.
- A photo behind the text → darken or blur the area under the text, or move the text to a solid band.

## Done when

- Each requested size exists as a PNG with `SIZE OK`.
- Every font line is `FONT OK`, or the user accepted a fallback.
- You looked at each PNG at full and at feed size, and the check list passes.
- The reply gives the PNG paths and the HTML folder.

## References

- `scripts/render.sh <html> <png> <width> <height> [scale]` - headless Chrome with a throwaway profile (never the user's), exact window size, scrollbars hidden, device scale factor; checks the PNG size; runs `font_report.py`. `TRANSPARENT=1` keeps the background transparent. Exit 1 on a render or size failure, 3 on a font problem.
- `scripts/font_report.py <html>` - the font check on its own: loads a copy of the page with a probe and prints `FONT OK`, `FONT SYSTEM`, `FONT MISSING`, `FACE ERROR`, `WEIGHT FAKED` and `FONT GENERIC` lines.
