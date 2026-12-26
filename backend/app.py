import json
import os
import asyncio
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from speech import router as speech_router
from fastapi.middleware.cors import CORSMiddleware
import edge_tts
from fastapi.middleware.cors import CORSMiddleware
import edge_tts

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(APP_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
JOBS_DIR = DATA_DIR / "jobs"
DB_PATH = DATA_DIR / "jobs.sqlite3"
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(4 * 1024**3)))
DEFAULT_CHUNK_MINUTES = int(os.getenv("DEFAULT_CHUNK_MINUTES", "15"))

for folder in (UPLOAD_DIR, JOBS_DIR):
    folder.mkdir(parents=True, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, filename TEXT NOT NULL,
                source_language TEXT NOT NULL, voice TEXT NOT NULL,
                chunk_minutes INTEGER NOT NULL, duration_seconds REAL,
                total_chunks INTEGER, completed_chunks INTEGER DEFAULT 0,
                message TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )
        """)


def update_job(job_id: str, **values):
    values["updated_at"] = datetime.now(timezone.utc).isoformat()
    assignments = ", ".join(f"{key}=?" for key in values)
    with db() as conn:
        conn.execute(
            f"UPDATE jobs SET {assignments} WHERE id=?",
            [*values.values(), job_id],
        )


def get_job(job_id: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return dict(row) if row else None


def run_probe(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-1500:] or "ffprobe failed")
    return float(result.stdout.strip())


def prepare_chunks(job_id: str, source: Path, chunk_minutes: int):
    try:
        update_job(job_id, status="inspecting", message="កំពុងពិនិត្យវីដេអូ")
        duration = run_probe(source)
        if duration <= 0:
            raise RuntimeError("Video duration is unavailable")
        chunk_seconds = chunk_minutes * 60
        total = (int(duration) + chunk_seconds - 1) // chunk_seconds
        out_dir = JOBS_DIR / job_id / "chunks"
        out_dir.mkdir(parents=True, exist_ok=True)
        update_job(job_id, status="splitting", duration_seconds=duration,
                   total_chunks=total, message="កំពុងបែងចែកវីដេអូជាផ្នែកៗ")
        # Stream copy keeps this preparation step fast. Segment boundaries may
        # move to nearby keyframes; later dubbing must use each segment's timestamps.
        pattern = str(out_dir / "part_%04d.mp4")
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(source),
             "-map", "0", "-c", "copy", "-f", "segment",
             "-segment_time", str(chunk_seconds), "-reset_timestamps", "1",
             "-segment_format", "mp4", pattern],
            capture_output=True, text=True, timeout=6 * 60 * 60,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-2000:] or "ffmpeg split failed")
        actual = len(list(out_dir.glob("part_*.mp4")))
        update_job(job_id, status="prepared", total_chunks=actual,
                   completed_chunks=0,
                   message=f"បានបែងចែកវីដេអូជា {actual} ផ្នែក។ ជំហាន AI dubbing មិនទាន់បានភ្ជាប់ទេ។")
    except Exception as exc:
        update_job(job_id, status="failed", message=str(exc)[:2000])


init_db()
app = FastAPI(title="Khmer Dub AI API", version="0.1.0",
              description="Khmer AI SRT and voice generation API.")
app.include_router(speech_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {"name": "Khmer Dub AI API", "status": "ok", "docs": "/docs"}


@app.get("/health")
def health():
    return {"ok": True, "ffmpeg": shutil.which("ffmpeg") is not None,
            "ffprobe": shutil.which("ffprobe") is not None}


@app.post("/api/jobs", status_code=202)
async def create_job(
    background_tasks: BackgroundTasks,
    video: UploadFile = File(...),
    source_language: str = Form("zh"),
    voice: str = Form("km-male"),
    chunk_minutes: int = Form(DEFAULT_CHUNK_MINUTES),
):
    if not video.filename:
        raise HTTPException(400, "Missing filename")
    suffix = Path(video.filename).suffix.lower()
    if suffix not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
        raise HTTPException(415, "Unsupported video format")
    if not 5 <= chunk_minutes <= 60:
        raise HTTPException(400, "chunk_minutes must be between 5 and 60")
    job_id = str(uuid.uuid4())
    safe_name = Path(video.filename).name
    destination = UPLOAD_DIR / f"{job_id}{suffix}"
    size = 0
    try:
        with destination.open("wb") as target:
            while True:
                block = await video.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"Upload exceeds {MAX_UPLOAD_BYTES} bytes")
                target.write(block)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await video.close()
    if size == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(400, "Uploaded file is empty")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            """INSERT INTO jobs
            (id,status,filename,source_language,voice,chunk_minutes,message,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (job_id, "queued", safe_name, source_language, voice, chunk_minutes,
             "ទទួលបានវីដេអូហើយ", now, now),
        )
    background_tasks.add_task(prepare_chunks, job_id, destination, chunk_minutes)
    return {"job_id": job_id, "status": "queued",
            "status_url": f"/api/jobs/{job_id}",
            "note": "Upload received. This prepares video chunks only; AI dubbing is not connected yet."}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/jobs/{job_id}/chunks")
def list_chunks(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    folder = JOBS_DIR / job_id / "chunks"
    files = sorted(folder.glob("part_*.mp4")) if folder.exists() else []
    return {"job_id": job_id, "chunks": [
        {"name": item.name, "size_bytes": item.stat().st_size}
        for item in files
    ]}



def mix_one_chunk(video_path: Path, voice_path: Path, output_path: Path, keep_original_audio: bool):
    """Mux one supplied Khmer voice track with its matching video chunk."""
    if keep_original_audio:
        graph = "[0:a]volume=0.18[original];[1:a]volume=1.0[voice];[original][voice]amix=inputs=2:duration=longest:dropout_transition=2[aout]"
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path),
               "-i", str(voice_path), "-filter_complex", graph, "-map", "0:v:0",
               "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
               "-shortest", str(output_path)]
    else:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path),
               "-i", str(voice_path), "-map", "0:v:0", "-map", "1:a:0",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(output_path)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=2 * 60 * 60)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-2000:] or "FFmpeg audio mix failed")


@app.post("/api/jobs/{job_id}/export", status_code=202)
async def export_dubbed_video(
    job_id: str,
    voice_segments: List[UploadFile] = File(..., description="One Khmer audio file per video chunk, in chunk order"),
    keep_original_audio: bool = Form(False),
):
    """Mix supplied Khmer voice tracks into prepared chunks and export an MP4."""
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] != "prepared":
        raise HTTPException(409, "Video must be prepared before export")
    chunks_dir = JOBS_DIR / job_id / "chunks"
    chunks = sorted(chunks_dir.glob("part_*.mp4"))
    if not chunks:
        raise HTTPException(409, "No prepared video chunks found")
    if len(voice_segments) != len(chunks):
        raise HTTPException(400, f"Expected {len(chunks)} voice segments in chunk order")
    allowed = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac"}
    export_dir = JOBS_DIR / job_id / "export"
    export_dir.mkdir(parents=True, exist_ok=True)
    mixed = []
    try:
        for i, (chunk, upload) in enumerate(zip(chunks, voice_segments)):
            suffix = Path(upload.filename or "").suffix.lower()
            if suffix not in allowed:
                raise HTTPException(415, f"Unsupported audio format for segment {i + 1}")
            voice_path = export_dir / f"voice_{i:04d}{suffix}"
            output_path = export_dir / f"dubbed_{i:04d}.mp4"
            with voice_path.open("wb") as target:
                while True:
                    data = await upload.read(1024 * 1024)
                    if not data:
                        break
                    target.write(data)
            if voice_path.stat().st_size == 0:
                raise HTTPException(400, f"Voice segment {i + 1} is empty")
            mix_one_chunk(chunk, voice_path, output_path, keep_original_audio)
            mixed.append(output_path)
        concat = export_dir / "concat.txt"
        concat.write_text("".join("file '" + p.name + "'\n" for p in mixed), encoding="utf-8")
        final_path = export_dir / "khmer-dubbed.mp4"
        result = subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "concat",
             "-safe", "0", "-i", str(concat), "-c", "copy", str(final_path)],
            capture_output=True, text=True, timeout=6 * 60 * 60, cwd=str(export_dir))
        if result.returncode != 0:
            raise RuntimeError(result.stderr[-2000:] or "FFmpeg concat failed")
        update_job(job_id, status="exported", completed_chunks=len(chunks),
                   message="បានបង្កើត MP4 ដាក់សំឡេងខ្មែររួចរាល់")
        return {"job_id": job_id, "status": "exported",
                "file": str(final_path.relative_to(DATA_DIR)),
                "chunks_exported": len(chunks),
                "note": "Voice segments are supplied by the caller; AI TTS and music separation are not included."}
    except HTTPException:
        raise
    except Exception as exc:
        update_job(job_id, status="failed", message=str(exc)[:2000])
        raise HTTPException(500, f"Export failed: {str(exc)[:1000]}")
    finally:
        for upload in voice_segments:
            await upload.close()


@app.get("/api/jobs/{job_id}/export")
def export_status(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    output = JOBS_DIR / job_id / "export" / "khmer-dubbed.mp4"
    if not output.exists():
        raise HTTPException(404, "Export file not found")
    return {"job_id": job_id, "status": job["status"],
            "file": str(output.relative_to(DATA_DIR)), "size_bytes": output.stat().st_size}


TTS_DIR = DATA_DIR / "tts"
TTS_DIR.mkdir(parents=True, exist_ok=True)
KHMER_MALE_VOICE = "km-KH-PisethNeural"
MAX_TTS_CHARS = int(os.getenv("MAX_TTS_CHARS", "3000"))


@app.get("/api/tts/voices")
def tts_voices():
    return {"voices": [{
        "id": KHMER_MALE_VOICE,
        "language": "km-KH",
        "gender": "male",
        "display_name": "Piseth",
        "provider": "Microsoft Edge TTS",
    }], "selected_voice": KHMER_MALE_VOICE}


@app.post("/api/tts", status_code=200)
async def generate_khmer_speech(text: str = Form(...)):
    """Convert Khmer text into an MP3 using the fixed Khmer male neural voice."""
    cleaned = text.strip()
    if not cleaned:
        raise HTTPException(400, "Text is required")
    if len(cleaned) > MAX_TTS_CHARS:
        raise HTTPException(413, f"Text exceeds {MAX_TTS_CHARS} characters; split it into smaller parts")
    output = TTS_DIR / f"{uuid.uuid4().hex}.mp3"
    try:
        communicate = edge_tts.Communicate(cleaned, KHMER_MALE_VOICE)
        await asyncio.wait_for(communicate.save(str(output)), timeout=180)
        if not output.exists() or output.stat().st_size == 0:
            raise RuntimeError("TTS provider returned an empty audio file")
        return FileResponse(
            path=str(output), media_type="audio/mpeg",
            filename="khmer-male-piseth.mp3",
            headers={"X-TTS-Voice": KHMER_MALE_VOICE},
        )
    except asyncio.TimeoutError:
        output.unlink(missing_ok=True)
        raise HTTPException(504, "Khmer TTS request timed out; try a shorter text segment")
    except HTTPException:
        output.unlink(missing_ok=True)
        raise
    except Exception as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(502, f"Khmer TTS provider error: {str(exc)[:500]}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
