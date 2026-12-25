# Khmer Dub AI

Khmer-language video dubbing project. The current repository includes a static frontend prototype and a starter FastAPI backend.

## Current status

- Frontend: `index.html` (prototype UI).
- Backend: video upload, job status, FFprobe duration inspection, and FFmpeg chunk preparation.
- Not implemented yet: Chinese speech recognition, Chinese-to-Khmer translation, Khmer male text-to-speech, audio mixing, and final MP4 export.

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

The upload endpoint accepts MP4, MOV, MKV, WEBM and M4V. The backend currently prepares chunks only; it does not yet generate a dubbed video.

## Deploy

A starter Render blueprint is included in `render.yaml`. It is configured for a free web service and a 1 GiB upload cap. Free hosting has ephemeral storage, limited CPU/RAM, and may sleep; it is not suitable for reliable processing of 2-hour movies. Use persistent disk/object storage and a background worker or GPU server for production.

## Next engineering steps

1. Connect a Chinese ASR model/service and preserve timestamps.
2. Add Chinese-to-Khmer translation with a configurable provider.
3. Select and validate a Khmer male TTS voice/provider.
4. Generate speech per timed segment, mix with background audio, and mux the final MP4.
5. Move long-running work to a persistent job queue and object storage.
