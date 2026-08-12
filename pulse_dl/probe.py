"""Lectura de las características reales del archivo con ffprobe.

La duración y el bitrate del catálogo salen de aquí, nunca de la metadata que
declara la fuente: es el único dato que corresponde al archivo que de verdad
quedó en disco.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .tools import require_tool

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


@dataclass(frozen=True)
class AudioInfo:
    """Lo que ffprobe dice del archivo final."""

    duration: int
    bitrate: int | None
    codec: str | None
    sample_rate: int | None
    channels: int | None
    size_bytes: int

    def to_dict(self) -> dict:
        return {
            "duration": self.duration,
            "bitrate": self.bitrate,
            "codec": self.codec,
            "sampleRate": self.sample_rate,
            "channels": self.channels,
            "sizeBytes": self.size_bytes,
        }


def probe(path: Path) -> AudioInfo:
    """Interroga el archivo. Lanza si ffprobe falla o el archivo no es audio."""
    ffprobe = require_tool("ffprobe")
    result = subprocess.run(
        [
            str(ffprobe),
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            "-select_streams", "a:0",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe falló sobre {path.name}: {result.stderr.strip()}")

    data = json.loads(result.stdout or "{}")
    container = data.get("format", {})
    streams = data.get("streams", [])
    if not streams:
        raise RuntimeError(f"{path.name} no contiene ninguna pista de audio")
    stream = streams[0]

    duration_raw = container.get("duration") or stream.get("duration") or 0
    bitrate_raw = container.get("bit_rate") or stream.get("bit_rate")

    return AudioInfo(
        duration=round(float(duration_raw)),
        bitrate=round(int(bitrate_raw) / 1000) if bitrate_raw else None,
        codec=stream.get("codec_name"),
        sample_rate=int(stream["sample_rate"]) if stream.get("sample_rate") else None,
        channels=stream.get("channels"),
        size_bytes=path.stat().st_size,
    )
