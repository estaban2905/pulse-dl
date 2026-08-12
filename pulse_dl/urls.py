"""Lectura y validación de la lista de URLs."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse


@dataclass(frozen=True)
class UrlList:
    """Resultado de interpretar lo que el usuario pegó o importó."""

    valid: tuple[str, ...]
    invalid: tuple[str, ...]
    duplicates: tuple[str, ...]
    truncated: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        parts = [f"{len(self.valid)} válidas"]
        if self.invalid:
            parts.append(f"{len(self.invalid)} inválidas")
        if self.duplicates:
            parts.append(f"{len(self.duplicates)} duplicadas")
        if self.truncated:
            parts.append(f"⚠ {len(self.truncated)} parecen cortadas")
        return " · ".join(parts)


def looks_truncated(url: str) -> bool:
    """Detecta el pegado incompleto más habitual: un id de YouTube a medias.

    Los identificadores de YouTube tienen exactamente 11 caracteres. Cuando la
    URL se corta al copiarla, yt-dlp falla igualmente, pero avisar aquí ahorra
    la espera y deja claro que el problema está en la URL, no en la descarga.
    """
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.")
    if host not in ("youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"):
        return False

    if host == "youtu.be":
        video_id = parsed.path.strip("/").split("/")[0]
    else:
        query = parse_qs(parsed.query)
        video_id = (query.get("v") or [""])[0]

    return bool(video_id) and len(video_id) != 11


def _looks_like_url(candidate: str) -> bool:
    parsed = urlparse(candidate)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _canonical(url: str) -> str:
    """Clave de comparación para detectar duplicados escritos distinto."""
    parsed = urlparse(url.strip())
    netloc = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    # La query importa: en muchas plataformas el identificador viaja ahí.
    return f"{netloc}{path}?{parsed.query}"


def is_playlist(url: str) -> bool:
    """¿Es esto una lista entera, y no un vídeo que está dentro de una?

    La distinción es lo que hace seguro expandir sin preguntar. Una URL de
    YouTube arrastra a menudo el `list=` de la lista desde la que se copió:
    tratarla como lista bajaría el álbum entero cuando solo se pedía una
    canción. Solo hay lista de verdad cuando **no** hay vídeo concreto.

    Vale igual para `music.youtube.com`, que usa los mismos parámetros.
    """
    parsed = urlparse(url.strip())
    if parsed.netloc.lower().removeprefix("www.") not in (
        "youtube.com", "music.youtube.com", "m.youtube.com", "youtu.be"
    ):
        return False
    query = parse_qs(parsed.query)
    if query.get("v"):
        return False
    return bool(query.get("list")) or parsed.path.rstrip("/").endswith("/playlist")


def parse_urls(text: str) -> UrlList:
    """Interpreta texto pegado: una URL por línea, ignorando comentarios."""
    valid: list[str] = []
    invalid: list[str] = []
    duplicates: list[str] = []
    truncated: list[str] = []
    seen: set[str] = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Tolera pegados con numeración o viñetas al principio.
        for prefix in ("- ", "* "):
            if line.startswith(prefix):
                line = line[len(prefix):].strip()
        candidate = line.split()[0] if line.split() else line

        if not _looks_like_url(candidate):
            invalid.append(line)
            continue

        key = _canonical(candidate)
        if key in seen:
            duplicates.append(candidate)
            continue
        seen.add(key)
        valid.append(candidate)
        # Se encola igualmente: la heurística podría equivocarse y no queremos
        # bloquear una descarga por ella. Solo avisamos.
        if looks_truncated(candidate):
            truncated.append(candidate)

    return UrlList(tuple(valid), tuple(invalid), tuple(duplicates), tuple(truncated))


def load_urls(path: Path) -> UrlList:
    """Carga URLs desde .txt (una por línea) o .csv (primera columna con URL)."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() != ".csv":
        return parse_urls(text)

    collected: list[str] = []
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        for cell in row:
            cell = cell.strip()
            if _looks_like_url(cell):
                collected.append(cell)
                break
    return parse_urls("\n".join(collected))
