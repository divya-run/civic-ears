"""Run ONE Ember extraction call on a single 30-minute chunk.

Usage (GitHub Actions, one-chunk workflow):
    python -u run_one_chunk.py --audio media/sanjose-council-2026-11-17.mp3 --start 1907

San Jose City Council, Nov 17 2026, item 8.1 (file 26-1220) starts at
1907 seconds in the Granicus recording. This script cuts exactly one
1800-second chunk (1907-3707), mono 16 kHz 32 kbps, and sends it to
Muse Ember once at reasoning effort low. Nothing else is sent to Ember.

Writes outputs/one_chunk_events.json and prints input_tokens,
output_tokens, cost_usd, and measured audio tokens per second
(input_tokens / 1800). Budget cap $8, trace traces/ember_trace.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from civic_ears.ember import Budget, Ember, cost_usd  # noqa: E402
from civic_ears.extract import EVENT_SCHEMA, PROMPT  # noqa: E402

CHUNK_SEC = 1800
EST_INPUT_TOKENS = CHUNK_SEC * 50 + 800  # 90,800, conservative 50 tok/sec
MAX_OUTPUT_TOKENS = 6000


def main() -> None:
    p = argparse.ArgumentParser(description="Send one 30-minute chunk to Ember.")
    p.add_argument("--audio", required=True, help="Local MP3 path, full meeting.")
    p.add_argument("--start", type=int, required=True, help="Chunk start offset in seconds.")
    p.add_argument("--precut", action="store_true",
                   help="Audio is already the 1800-second chunk starting at --start; use it as-is.")
    p.add_argument("--seconds", type=float, default=CHUNK_SEC,
                   help="Chunk length in seconds (default 1800; use the real length for a short last chunk).")
    p.add_argument("--out", default="outputs/one_chunk_events.json",
                   help="Where to write the extracted events JSON.")
    p.add_argument("--city", default="San Jose")
    p.add_argument("--body", default="City Council")
    p.add_argument("--date", default="2026-11-17")
    p.add_argument("--meeting-id", default="sanjose-council-2026-11-17")
    p.add_argument("--video-url", default="https://www.youtube.com/watch?v=_0PJCKH23k8",
                   help="Source video URL recorded on each extracted event.")
    p.add_argument("--budget", type=float, default=float(os.environ.get("BUDGET_STOP_USD", "8.00")))
    a = p.parse_args()

    src = Path(a.audio)
    if not src.exists():
        sys.exit(f"Audio file not found: {src}")

    budget = Budget.load(a.budget, ROOT / "traces" / "ember_trace.jsonl")
    ember = Ember(budget, mock=False, effort="low")

    chunk_sec = a.seconds
    est_input = int(chunk_sec * 50 + 800)
    with tempfile.TemporaryDirectory() as td:
        chunk = Path(td) / "chunk.mp3"
        if a.precut:
            chunk.write_bytes(src.read_bytes())
        else:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a.start), "-t", str(chunk_sec),
                 "-i", str(src), "-ac", "1", "-ar", "16000", "-b:a", "32k", str(chunk)],
                check=True,
            )
        prompt = PROMPT.format(
            offset=a.start, body=a.body, city=a.city, date=a.date)
        out = ember.call(
            task="extract_events",
            parts=[ember.text_part(prompt), ember.audio_part(chunk)],
            schema=EVENT_SCHEMA,
            est_input_tokens=est_input,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            audio_seconds=float(chunk_sec),
            meta={"meeting_id": a.meeting_id, "chunk_offset": a.start},
        )

    events = out.get("events", [])
    for e in events:
        e.update(meeting_id=a.meeting_id, city=a.city, body=a.body,
                 date=a.date, source="audio", video_url=a.video_url)

    out_path = ROOT / a.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(events, indent=2))

    in_tok = budget.input_tokens
    out_tok = budget.output_tokens
    cost = cost_usd(in_tok, out_tok)
    print(f"events: {len(events)}")
    print(f"input_tokens: {in_tok}")
    print(f"output_tokens: {out_tok}")
    print(f"cost_usd: {cost:.6f}")
    print(f"measured_audio_tokens_per_sec: {in_tok / chunk_sec:.2f}")
    print(f"spent_usd_total: {budget.spent_usd:.6f}")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
