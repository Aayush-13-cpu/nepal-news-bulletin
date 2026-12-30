# News Savy: automated world news short

This folder is one half of the News Savy repository; the long bulletin is the other. `python3 generate.py short` in the repository root builds the reel and downloads it.

Every day GitHub's runners read the world news, write a script, voice it, animate it on a 3D satellite globe and publish a vertical 1080×1920 video under **Releases**. Everything is open source and nothing runs on your computer.

| Step | File | What it does |
|---|---|---|
| Scrape | `pipeline/scrape.py`, `sources.json` | Feeds of the last 24 hours, grouped by event, ranked by how many newsrooms report it |
| Write | `pipeline/write.py` | Qwen3.5-9B on the runner. Code rejects numbers, names and places that are not in the articles |
| Clips | `pipeline/clips.py`, `accounts.json` | Real footage of each event: a Bluesky search plus official and newsroom accounts on X, Telegram and Bluesky. The model marks every post, then looks at the best ones and drops text cards, studio talk and graphics |
| Build | `pipeline/build.py`, `audio.py`, `media.py` | Kokoro voice, word timings, sounds, map crops, flags, freely licensed photos |
| Faces | `pipeline/people.py` | Openly licensed Wikipedia portraits of leaders, cut out, that pop up when they are named |
| Posts | `pipeline/posts.py`, `engine/post.html` | 5 to 10 branded pictures (1080×1350) from the same stories: a cover, one for each story, and the big numbers, with captions to paste |
| Render | `render.mjs`, `engine/` | three.js in headless Chrome, on 16 machines at once |
| Release | `../.github/workflows/news-short.yml` | Joins the parts, checks the length, creates the release with sources and photo credits |

## Use it

- **Daily:** runs by itself at 04:10 UTC. Change the `cron` line in the workflow.
- **Now:** `python3 generate.py short` in the repository root, or Actions → news-short → Run workflow
- **Your own story:** copy `stories/test.json`, edit it, then `python3 generate.py short --story mine.json` in the root
- **Channel name, colours, voice, pronunciation:** `channel.json`

## Look at a change without a full render

```bash
python -m pipeline.build stories/test.json       # fills work/
node render.mjs --stills shots 1.2 5 20          # single frames
python -m pipeline.posts stories/test.json && node render.mjs --posts shots  # the news posts
node render.mjs --gallery props.jpg              # every map prop
python -m pytest -q
```

## Before you upload

Watch the video and compare it with the sources in the release notes: the checks catch invented numbers and names, not every wrong nuance. The voice is synthetic, so tick the platform's AI disclosure. Copy the photo credits into the description, the CC BY licenses require it.

Read each news post too: its text comes from the same story, and `post-captions.txt` has the caption, source and picture credit for each one.

Clips from social media, and the stills in the posts, belong to whoever posted them. The credit on the card is not a license: check each clip in the release notes before you publish.
