# Civic Ears

**Live demo: https://divya-run.github.io/civic-ears/**

**Muse Ember listens to every city council and planning meeting, then tells each resident only what affects their block, while there's still time to speak up.**

Most people never watch a four-hour council meeting, so they find out about a rezoning or a data center after the vote. In Festus, MO, the data center went through five public meetings over 154 days before the final 6–2 vote on March 30, 2026. A week later, voters removed every incumbent on the ballot. Civic Ears would have alerted nearby residents at the first of those meetings.

## How it works

1. **Collect:** meeting recordings (YouTube, Granicus) via `yt-dlp`, plus agenda/minutes PDFs.
2. **Chunk:** 30-minute mono 16 kHz MP3 slices, so every call stays under Ember's 200K-token long-context tier.
3. **Ember listens:** native audio input → schema-guaranteed JSON per agenda item: place, stage, vote, impact 1–5, next deadline, clip timestamps (`civic_ears/extract.py`).
4. **Place:** US Census geocoder, then OpenStreetMap, then per-city hints (`civic_ears/geo.py`).
5. **Rank:** distance × interest × impact × how close the item is to a vote (`civic_ears/alerts.py`).
6. **Alert:** a second Ember pass at minimal reasoning effort writes the alert and a neutral comment email.

## Budget safety (read this first)

The Meta spend-limit alert **only emails you; it doesn't stop usage**, and going over $10 disqualifies the entry. So `civic_ears/ember.py`:

- refuses any call whose worst-case cost would push total spend past `--budget` (default **$8**);
- rebuilds running spend from `traces/ember_trace.jsonl` on every start, so restarts can't overspend;
- refuses requests over 190K input tokens (avoids the higher long-context rate);
- runs extraction at reasoning effort `low` (Ember defaults to `max`, and reasoning tokens bill as output);
- measures the real audio tokens-per-second on the first call and uses that for every later estimate.

## Measured results (real Ember runs, Dec 1-2, 2026)

- San Jose City Council, Nov 17, 2026, 6,601 seconds of audio, 4 extraction calls: 5 events merged, including Item 8.1, the data center approval pause, impact 5, passed unanimously, next step Dec 8, 2026, 1:30 p.m. vote on standards and the urgency ordinance.
- Coverage note: the chunks heard 0-1800 s, 1907-3707 s, 3600-5400 s and 5400-6601 s, so 1800-1907 s (1 minute 47 seconds, about 2% of the meeting) was never heard, and 3600-3707 s was heard twice and merged. The event list covers 98% of the audio.
- Alert pass (1 call, effort minimal): 1 alert written for Item 8.1, neutral email with a bracketed blank for the resident's own view.
- The pipeline run logged in traces/ember_trace.jsonl: 5 Ember calls, 83,759 input tokens, 4,390 output tokens, $0.0106. Across all development and testing on this account, the Meta dashboard shows 23 requests, about 91k input tokens, 11k output tokens, and about $0.02 of the $10 credit used. The dashboard total includes earlier experiments on a different, dropped project, which is why it is higher than the pipeline log.
- A full 110-minute meeting is only about 84K audio tokens, so even a whole meeting fits in one call at the standard rate, and costs about $0.01 against the $8 code cap.
- Fairfield Nov 10, 2026: YouTube blocked the audio download on every client ("sign in to confirm you're not a bot"), so no Fairfield events were extracted. Festus: the city's YouTube channel has no council meetings after May 27, 2025, so the Festus replay stays on hand-written seed items from news reports, as labelled in the demo.
- The demo voiceover was generated with Meta Muse speech. Civic Ears itself calls no model other than Ember; the voiceover and this agent's coding help are the only other AI involvement.

## Run it

```bash
pip install openai pyyaml yt-dlp      # plus ffmpeg on your PATH
export MODEL_API_KEY=...              # from dev.meta.ai

# 0. Dry run, no key, no spend (makes a silent-ish test tone first)
mkdir -p tests/fixtures/media && ffmpeg -f lavfi -i "sine=frequency=440:duration=4000" -ac 1 -ar 16000 -b:a 16k tests/fixtures/media/test_meeting.mp3
python -m civic_ears.cli run --manifest tests/fixtures/test_manifest.yaml --mock --offline --fresh

# 1. Paste recording URLs into manifests/california.yaml (and festus.yaml), then
python -m civic_ears.cli fetch --manifest manifests/california.yaml
#    and add `audio: media/<id>.mp3` to each meeting

# 2. Calibrate on ONE meeting and check the cost it prints
python -m civic_ears.cli run --manifest manifests/california.yaml --limit 1 --budget 8

# 3. Scale up (it stops itself at the cap and keeps what it has)
python -m civic_ears.cli run --manifest manifests/california.yaml --budget 8

# 4. Alerts for an address
python -m civic_ears.cli alerts --address "200 E Santa Clara St, San Jose, CA" \
  --city "San Jose" --interests data_center,housing --radius 1.5

# 5. Usage table for the submission
python -m civic_ears.cli report       # writes traces/USAGE.md
```

Open the demo with `cd web && python -m http.server` → http://localhost:8000. Once `web/data/events.json` exists, the Live view adds Ember's events (marked "from Ember", with jump-to-clip links) to the built-in sample items.

## Repo map

```
civic_ears/ember.py     Responses API client, budget guard, token trace
civic_ears/extract.py   chunking + extraction schema + prompt
civic_ears/geo.py       geocoding + distance
civic_ears/alerts.py    ranking + alert/email writer
civic_ears/cli.py       fetch / run / alerts / report
run_one_chunk.py        one 30-min chunk through Ember (Actions entry point)
run_alerts.py           alert-writing pass over merged events
merge_events.py         merge chunk outputs into web/data/events.json
merge_expansion.py      merge expansion outputs, recompute stats
manifests/              Festus replay + live California meetings
web/index.html          demo: Festus replay, live California alerts, cost model
demo/civic-ears-demo.mp4  3-minute demo video (180 s, 1280x720)
screenshots/           real renders of the demo at 390px and 1280px
traces/                 ember_trace.jsonl (every call), USAGE.md
```

## Sources for the demo's sample items

Festus: St. Louis Public Radio, KCUR, Leader Publications, E&E News, City of Festus statement (Feb 25, 2026). Independence: KCUR, Newsweek. San Jose: KQED (Aug 2026). Fairfield: ABC10 via FourWeekMBA. Monterey Park: LA Times, Planetizen, KABC. The sample items were written by hand from this reporting; the pipeline replaces them with Ember output.

Built for the Meta Muse Ember Hackathon, Nov 23 to Dec 2, 2026.
