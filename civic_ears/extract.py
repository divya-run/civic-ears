"""Turn a meeting (audio, video, agenda/minutes PDF, or transcript) into events.

One meeting is cut into ~30-minute audio chunks so each request stays well
under the 200K-token long-context price tier. Ember listens to each chunk
and returns schema-guaranteed JSON: one record per agenda item discussed.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from .ember import Ember

TOPICS = ["housing", "data_center", "zoning_land_use", "traffic_parking",
          "transit", "utilities_rates", "taxes_budget", "schools", "parks",
          "public_safety", "environment", "business", "other"]
STAGES = ["introduced", "discussed", "public_hearing", "recommended",
          "approved", "denied", "continued", "moratorium", "withdrawn"]


def _nullable(t: str) -> dict:
    return {"type": [t, "null"]}


EVENT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["events"],
    "properties": {"events": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["title", "plain_summary", "topic", "stage", "location_text",
                     "parcel_or_address", "impact", "impact_reason", "vote",
                     "public_comment", "next_step", "clip_start_sec",
                     "clip_end_sec", "key_quote", "speaker"],
        "properties": {
            "title": {"type": "string"},
            "plain_summary": {"type": "string",
                              "description": "2 sentences a resident understands; no jargon"},
            "topic": {"type": "string", "enum": TOPICS},
            "stage": {"type": "string", "enum": STAGES},
            "location_text": _nullable("string"),
            "parcel_or_address": _nullable("string"),
            "impact": {"type": "integer", "minimum": 1, "maximum": 5},
            "impact_reason": {"type": "string"},
            "vote": {"type": ["object", "null"], "additionalProperties": False,
                     "required": ["yes", "no", "abstain", "result"],
                     "properties": {"yes": _nullable("integer"),
                                    "no": _nullable("integer"),
                                    "abstain": _nullable("integer"),
                                    "result": _nullable("string")}},
            "public_comment": {"type": "object", "additionalProperties": False,
                               "required": ["speakers", "mostly"],
                               "properties": {
                                   "speakers": _nullable("integer"),
                                   "mostly": {"type": "string",
                                              "enum": ["support", "oppose", "mixed", "none"]}}},
            "next_step": {"type": ["object", "null"], "additionalProperties": False,
                          "required": ["what", "date"],
                          "properties": {"what": {"type": "string"},
                                         "date": _nullable("string")}},
            "clip_start_sec": _nullable("integer"),
            "clip_end_sec": _nullable("integer"),
            "key_quote": _nullable("string"),
            "speaker": _nullable("string"),
        }}}},
}

PROMPT = """You are a civic reporter listening to part of a public meeting.
Meeting: {body} of {city}, {date}. This chunk starts at {offset} seconds into the recording.

List every agenda item that is actually discussed or voted on in this chunk.
Skip roll call, pledge, ceremonial proclamations and approvals of past minutes.
For each item:
- plain_summary: what changes for residents, in 2 short sentences.
- location_text / parcel_or_address: the most specific place named (street,
  intersection, parcel number, landmark), or null if citywide.
- impact 1-5: 5 = large physical project or rule that changes daily life for
  many residents (big development, rezoning, new fees, data centers, school
  closures); 1 = routine/administrative.
- clip_start_sec / clip_end_sec: absolute seconds in the full recording
  (add {offset} to times within this chunk).
- next_step: the next hearing, vote, or comment deadline if anyone mentions it.
- key_quote: one short verbatim sentence (under 20 words) that captures the item.
Return only items you heard. Do not guess votes you did not hear."""


def audio_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def split_audio(src: Path, chunk_sec: int, workdir: Path) -> list[tuple[Path, int, float]]:
    """Return (chunk_path, offset_sec, duration_sec). Mono 16 kHz mp3 keeps uploads small."""
    total = audio_duration(src)
    chunks = []
    offset = 0
    i = 0
    while offset < total:
        dst = workdir / f"{src.stem}_{i:03d}.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(offset), "-t", str(chunk_sec),
             "-i", str(src), "-ac", "1", "-ar", "16000", "-b:a", "32k", str(dst)], check=True)
        chunks.append((dst, offset, min(chunk_sec, total - offset)))
        offset += chunk_sec
        i += 1
    return chunks


def extract_meeting(ember: Ember, meeting: dict, base_dir: Path,
                    chunk_sec: int = 1800, mock_events: list | None = None) -> list[dict]:
    """meeting: {id, city, body, date, audio|video|pdf|transcript, video_url?}"""
    ctx = {k: meeting.get(k, "") for k in ("city", "body", "date")}
    events: list[dict] = []

    def tag(evs, source):
        for e in evs:
            e.update(meeting_id=meeting["id"], city=meeting["city"], body=meeting["body"],
                     date=meeting["date"], source=source,
                     video_url=meeting.get("video_url"))
        return evs

    media = meeting.get("audio") or meeting.get("video")
    if media:
        src = (base_dir / media).resolve()
        with tempfile.TemporaryDirectory() as td:
            for path, offset, dur in split_audio(src, chunk_sec, Path(td)):
                est = int(dur * ember.budget.audio_tokens_per_sec) + 800
                out = ember.call(
                    task="extract_events",
                    parts=[ember.text_part(PROMPT.format(offset=offset, **ctx)),
                           ember.audio_part(path)],
                    schema=EVENT_SCHEMA, est_input_tokens=est, audio_seconds=dur,
                    meta={"meeting_id": meeting["id"], "chunk_offset": offset},
                    mock_response={"events": [e for e in (mock_events or [])
                                              if offset <= (e.get("clip_start_sec") or 0) < offset + chunk_sec]})
                events += tag(out.get("events", []), "audio")
    if meeting.get("pdf"):
        pdf = (base_dir / meeting["pdf"]).resolve()
        out = ember.call(
            task="extract_events_pdf",
            parts=[ember.text_part(PROMPT.format(offset=0, **ctx) +
                                   "\nThis is the agenda/minutes PDF, not audio; clip times are null."),
                   ember.file_part(pdf)],
            schema=EVENT_SCHEMA, est_input_tokens=60_000,
            meta={"meeting_id": meeting["id"]},
            mock_response={"events": mock_events or []})
        events += tag(out.get("events", []), "pdf")
    if meeting.get("transcript"):
        text = (base_dir / meeting["transcript"]).read_text()
        out = ember.call(
            task="extract_events_transcript",
            parts=[ember.text_part(PROMPT.format(offset=0, **ctx) + "\n\nTRANSCRIPT:\n" + text)],
            schema=EVENT_SCHEMA, est_input_tokens=len(text) // 3 + 800,
            meta={"meeting_id": meeting["id"]},
            mock_response={"events": mock_events or []})
        events += tag(out.get("events", []), "transcript")
    return events


def dump(events: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(events, indent=2))
