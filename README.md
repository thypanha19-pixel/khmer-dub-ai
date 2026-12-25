# Khmer Dub AI

Khmer-language video dubbing project. The current repository includes a static frontend prototype and a starter FastAPI backend.

## Current status

- Frontend: `index.html` (prototype UI).
- Backend: video upload, job status, FFprobe duration inspection, and FFmpeg chunk preparation.
- Implemented starter endpoints: Khmer male TTS via Edge TTS (`km-KH-PisethNeural`), FFmpeg audio mixing, and MP4 export from supplied voice segments.
- Not implemented yet: Chinese speech recognition, Chinese-to-Khmer translation, automatic timestamp alignment, and background-music separation.

## Run locally

Requirements: Python 3.11+, FFmpeg and FFprobe.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload --host 0.0.0.0 --port 8000
```

Open http://localhost:8000/docs.

## API

- `GET /health` — service health.
- `POST /api/jobs` — upload a video as multipart field `video`; optional fields: `source_language` (default `zh`), `voice` (default `km-male`), `chunk_minutes` (5–60, default 15).
- `GET /api/jobs/{job_id}` — job status.
- `GET /api/jobs/{job_id}/chunks` — prepared chunk list.
- `GET /api/tts/voices` — configured Khmer male voice.
- `POST /api/tts` — multipart field `text`; returns an MP3 using the fixed Khmer male voice (maximum 3,000 characters by default).
- `POST /api/jobs/{job_id}/export` — multipart `voice_segments` (one audio file per prepared video chunk, in chunk order) and optional `keep_original_audio` (default false); creates the dubbed MP4.
- `GET /api/jobs/{job_id}/export` — export file metadata.

The upload endpoint accepts MP4, MOV, MKV, WEBM and M4V. The TTS endpoint generates Khmer male speech, and the export endpoint mixes already-generated voice segments into prepared video chunks. The caller must still split translated dialogue into timed segments and submit one matching audio file per chunk. Chinese ASR, translation, timing alignment and music separation are not included yet.

## Deploy

A starter Render blueprint is included in `render.yaml`. It is configured for a free web service and a 1 GiB upload cap. Free hosting has ephemeral storage, limited CPU/RAM, and may sleep; it is not suitable for reliable processing of 2-hour movies. Use persistent disk/object storage and a background worker or GPU server for production.

## Next engineering steps

1. Connect a Chinese ASR model/service and preserve timestamps.
1. Add Chinese-to-Khmer translation with a configurable provider.
2. Add timestamped dialogue segmentation and automatic orchestration from ASR through TTS.
3. Improve audio mixing and background-music preservation/separation.
4. Move long-running work to a persistent job queue and object storage.
