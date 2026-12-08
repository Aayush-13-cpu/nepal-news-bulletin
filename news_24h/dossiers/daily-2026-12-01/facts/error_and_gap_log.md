| UTC | Stage | Type | Intended | Actual | Fix |
| --- | --- | --- | --- | --- | --- |
| 2026-12-01T07:32:49.496666+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for eco-int-2 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:49.498884+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for eco-int-3 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:49.866230+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for fin-nat-3 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:51.275469+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for fin-nat-2 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:51.278030+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for spo-nat-2 | no readable text from 4 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:51.279875+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for spo-nat-3 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:32:54.512659+00:00 | news_24h | INTENDED_NOT_DONE | Extract article text for fin-nat-1 | no readable text from 1 member URL(s) (Google News redirects are not readable) | Story kept with feed summary only |
| 2026-12-01T07:35:16.516742+00:00 | news_24h | INTENDED_NOT_DONE | Harvest B-roll clip for financial/international | no video candidate in the 24h window | Phase 2 uses IMAGE_PAN / DATA_CARD beats |
| 2026-12-01T07:53:27.431902+00:00 | news_desk | ERROR | Complete daily news stage | Stage exited with status 143; see /home/sisyphus/Music/live/news channel/logs/daily-2026-12-01_20261201T073210Z_57544.log | Inspect the log and rerun |
| 2026-12-01T07:53:27.495233+00:00 | audit_run | INTENDED_NOT_DONE | Produce DAILY_BRIEF_NE.md | DAILY_BRIEF_NE.md missing or empty | Rerun the news-desk agent |
| 2026-12-01T07:53:27.495978+00:00 | audit_run | INTENDED_NOT_DONE | Produce production/narration_script_ne.txt | production/narration_script_ne.txt missing or empty | Rerun the news-desk agent |
| 2026-12-01T07:53:27.496403+00:00 | audit_run | INTENDED_NOT_DONE | Produce production/storyboard.json | production/storyboard.json missing or empty | Rerun the news-desk agent |
| 2026-12-03T19:27:08.260007+00:00 | render | WARNING | BEAT_10 B-roll clip clip-0970caac… (youtube Kc0FyT76FWg 0:10-0:40) | Clip is audio-only (2.9 s, no video stream); ffmpeg render failed on Kaggle run v7 | Renderer shows the beat's title card for audio-only clips; harvester now rejects audio-only downloads |
