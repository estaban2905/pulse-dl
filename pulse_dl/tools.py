"""Localización de los binarios externos (ffmpeg y ffprobe).

Un `winget install` deja los ejecutables en disco pero no siempre los expone en
el PATH de las sesiones ya abiertas. En vez de exigir un reinicio, buscamos en
las ubicaciones conocidas antes de rendirnos.
"""

from __future__ import annotations

import os
import shutil
from functools import lru_cache
from pathlib import Path

_WINGET_PACKAGES = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"


class MissingToolError(RuntimeError):
    """No se encontró un binario obligatorio."""


def _search_winget(binary: str) -> Path | None:
    if not _WINGET_PACKAGES.is_dir():
        return None
    for package in _WINGET_PACKAGES.glob("Gyan.FFmpeg*"):
        for found in package.rglob(binary):
            if found.is_file():
                return found
    return None


@lru_cache(maxsize=8)
def find_tool(name: str) -> Path | None:
    """Devuelve la ruta a `name` (sin extensión) o None si no está disponible."""
    binary = f"{name}.exe" if os.name == "nt" else name

    on_path = shutil.which(name)
    if on_path:
        return Path(on_path)

    env_override = os.environ.get(f"{name.upper()}_BINARY")
    if env_override and Path(env_override).is_file():
        return Path(env_override)

    return _search_winget(binary)


def require_tool(name: str) -> Path:
    path = find_tool(name)
    if path is None:
        raise MissingToolError(
            f"No se encontró «{name}». Instálalo con:  winget install Gyan.FFmpeg"
        )
    return path


def ffmpeg_dir() -> Path | None:
    """Carpeta que contiene ffmpeg, que es lo que yt-dlp espera recibir."""
    path = find_tool("ffmpeg")
    return path.parent if path else None


def missing_tools() -> list[str]:
    """Lista de binarios obligatorios que faltan, para avisar antes de empezar."""
    return [name for name in ("ffmpeg", "ffprobe") if find_tool(name) is None]
