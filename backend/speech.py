import os
import subprocess
import tempfile
from pathlib import Path

from deep_translator import GoogleTranslator
from faster_whisper import WhisperModel
from fastapi import APIRouter, HTTPException

router = APIRouter()
APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(APP_DIR / "data"))).resolve()
JOBS_DIR = DATA_DIR / "jobs"
MODEL_SIZE = os.getenv("WHISPER_MODEL", "base")
_model = None


def get_model():
    global _model
    if _model is None:
        _model = WhisperModel(
            MODEL_SIZE,
            device=os.getenv("WHISPER_DEVICE", "cpu"),
            compute_type=os.getenv("WHISPER_COMPUTE_TYPE", "int8"),
        )
    return _model


def media_duration(path: Path) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-1000:] or "ffprobe failed")
    return float(result.stdout.strip())


def translate_text(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    # Translate bounded pieces to avoid provider request-size limits.
    return GoogleTranslator(source="zh-CN", target="km").translate(text)


@router.post("/api/jobs/{job_id}/transcribe-translate")
def transcribe_translate(job_id: str):
    """Transcribe Mandarin speech, translate each timed segment to Khmer."""
    job_dir = JOBS_DIR / job_id
    chunks_dir = job_dir / "chunks"
    chunks = sorted(chunks_dir.glob("part_*.mp4")) if chunks_dir.exists() else []
    if not chunks:
        raise HTTPException(404, "Prepared video chunks not found")
    try:
        model = get_model()
        results = []
        offset = 0.0
        for chunk_index, chunk in enumerate(chunks):
            duration = media_duration(chunk)
            with tempfile.TemporaryDirectory() as tmp:
                audio_path = Path(tmp) / "speech.wav"
                extracted = subprocess.run(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                     "-i", str(chunk), "-vn", "-ac", "1", "-ar", "16000",
                     "-c:a", "pcm_s16le", str(audio_path)],
                    capture_output=True, text=True, timeout=2 * 60 * 60,
                )
                if extracted.returncode:
                    raise RuntimeError(extracted.stderr[-1000:] or "Audio extraction failed")
                segments, info = model.transcribe(
                    str(audio_path), language="zh", task="transcribe",
                    vad_filter=True, word_timestamps=False,
                )
                for segment in segments:
                    source = segment.text.strip()
                    if not source:
                        continue
                    try:
                        khmer = translate_text(source)
                    except Exception as exc:
                        raise RuntimeError(f"Translation failed at chunk {chunk_index + 1}: {exc}") from exc
                    results.append({
                        "id": len(results),
                        "chunk_index": chunk_index,
                        "start": round(offset + segment.start, 3),
                        "end": round(offset + segment.end, 3),
                        "source_text": source,
                        "translated_text": khmer,
                    })
            offset += duration
        output = {
            "job_id": job_id,
            "source_language": "zh",
            "target_language": "km",
            "model": MODEL_SIZE,
            "duration_seconds": round(offset, 3),
            "segments": results,
            "note": "Segment timestamps are retained. Translation does not alter the original time boundaries; adjust Khmer speech speed or split long lines during TTS to fit each interval.",
        }
        import json
        output_path = job_dir / "transcript_km.json"
        output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        return output
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Speech recognition/translation failed: {str(exc)[:1200]}")
