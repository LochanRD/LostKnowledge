"""transcribe stage: local speech-to-text with faster-whisper (optional extra)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lostknowledge.models import Stage
from lostknowledge.pipeline.errors import ErrorKind, StageError

SAMPLE_RATE = 16000


def transcription_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return True


def decode_audio(path: Path, sr: int = SAMPLE_RATE):
    """Decode any audio/video file to mono float32 at `sr` Hz with PyAV.

    faster-whisper has its own decoder, but 1.2.x passes an argument PyAV >= 19
    no longer accepts. Decoding here works on every PyAV version.
    Returns None if the file has no audio track.
    """
    import av
    import numpy as np

    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return None
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sr)
        chunks = []
        for frame in container.decode(stream):
            chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame))
        chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(None))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


@dataclass
class Transcript:
    text: str
    language: str | None
    segments: list[dict[str, Any]] = field(default_factory=list)


# (audio array, language or None) -> Transcript
Transcriber = Callable[[Any, str | None], Transcript]


def whisper_transcriber(model_name: str = "small", device: str = "auto") -> tuple[Transcriber, str]:
    """Load faster-whisper once. On Apple Silicon "auto" tries the MPS backend, falling back to CPU."""
    import platform

    from faster_whisper import WhisperModel

    if device == "auto":
        on_apple = platform.system() == "Darwin" and platform.machine() == "arm64"
        candidates = ["mps", "cpu"] if on_apple else ["auto"]
    else:
        candidates = [device]
    model, used, last_err = None, None, None
    for dev in candidates:
        try:
            model = WhisperModel(model_name, device=dev, compute_type="int8")
            used = dev
            break
        except Exception as e:  # backend unavailable on this machine
            last_err = e
    if model is None:
        raise RuntimeError(f"could not load whisper model {model_name!r}: {last_err}")

    state = {"model": model, "device": used}

    def run(audio, language):
        segments, info = state["model"].transcribe(
            audio,
            language=language,
            vad_filter=True,                    # skip music-only stretches (fewer hallucinations)
            beam_size=1,
            condition_on_previous_text=False,   # avoids repetition loops
        )
        return list(segments), info

    def transcribe(audio, language: str | None) -> Transcript:
        try:
            segments, info = run(audio, language)
        except Exception:
            if state["device"] != "mps":
                raise
            # The MPS backend is experimental; fall back to CPU for the rest of the run.
            state["model"], state["device"] = WhisperModel(model_name, device="cpu", compute_type="int8"), "cpu"
            segments, info = run(audio, language)
        segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                for s in segments if s.text.strip()]
        return Transcript(" ".join(s["text"] for s in segs), info.language, segs)

    return transcribe, f"faster-whisper/{model_name}"


class TranscribeStage:
    stage = Stage.TRANSCRIBE
    network = False

    def __init__(self, home: Path, model: str = "small", device: str = "auto",
                 language: str | None = None, transcriber: Transcriber | None = None,
                 model_label: str | None = None):
        self.home = home
        self.model, self.device, self.language = model, device, language
        self._transcriber = transcriber
        self.model_label = model_label or f"faster-whisper/{model}"

    def _get(self) -> Transcriber:
        if self._transcriber is None:
            self._transcriber, self.model_label = whisper_transcriber(self.model, self.device)
        return self._transcriber

    def prepare(self, video: sqlite3.Row) -> Transcript:
        if not video["media_path"]:
            raise StageError(ErrorKind.PERMANENT, "no downloaded media to transcribe")
        path = self.home / video["media_path"]
        if not path.exists():
            raise StageError(ErrorKind.PERMANENT,
                             f"media file missing: {video['media_path']} (re-download with `lk retry --permanent --stage media`)")
        try:
            audio = decode_audio(path)
        except Exception as e:
            raise StageError(ErrorKind.PERMANENT, f"could not decode audio: {e}"[:500]) from e
        if audio is None or len(audio) == 0:
            return Transcript("", None, [])
        return self._get()(audio, self.language)

    def apply(self, conn: sqlite3.Connection, video: sqlite3.Row, t: Transcript) -> list[Stage]:
        conn.execute(
            "INSERT OR REPLACE INTO transcripts (video_id, language, text, segments, model) VALUES (?, ?, ?, ?, ?)",
            (video["video_id"], t.language, t.text, json.dumps(t.segments, ensure_ascii=False), self.model_label),
        )
        return [Stage.INDEX]
