"""Construcción de la ficha a partir de lo que devuelve la fuente.

Hay dos orígenes con prioridades muy distintas:

1. Los campos musicales estructurados (`track`, `artists`, `album`,
   `release_year`). Cuando existen son exactos, porque vienen del panel de
   metadata que la plataforma asocia al contenido musical oficial —típicamente
   en las URLs de YouTube Music.
2. El título del vídeo, del que hay que *deducir* artista y canción.

El primero siempre gana. Deducir cuando el dato ya está escrito es fabricar
errores gratis.
"""

from __future__ import annotations

from typing import Any

from .models import TrackRecord
from .titles import parse_title


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def artist_from(info: dict[str, Any]) -> str | None:
    """Artista principal, tolerando las dos formas que usa yt-dlp."""
    artists = info.get("artists")
    if isinstance(artists, (list, tuple)) and artists:
        return _clean(artists[0])
    # Las versiones antiguas entregan una única cadena, a veces con varios
    # nombres separados por coma.
    single = _clean(info.get("artist"))
    if single:
        return _clean(single.split(",")[0])
    return None


def year_from(info: dict[str, Any]) -> int | None:
    """Año de lanzamiento, de `release_year` o de la fecha completa."""
    raw_year = info.get("release_year")
    if raw_year:
        try:
            return int(raw_year)
        except (TypeError, ValueError):
            pass

    release_date = _clean(info.get("release_date"))
    if release_date and len(release_date) >= 4 and release_date[:4].isdigit():
        year = int(release_date[:4])
        if 1900 <= year <= 2100:
            return year
    return None


def thumbnail_from(info: dict[str, Any]) -> str | None:
    """URL de la miniatura de mayor resolución disponible."""
    thumbnails = info.get("thumbnails")
    if isinstance(thumbnails, (list, tuple)) and thumbnails:
        def area(entry: dict) -> int:
            return (entry.get("width") or 0) * (entry.get("height") or 0)

        best = max(thumbnails, key=area)
        url = _clean(best.get("url"))
        if url:
            return url
    return _clean(info.get("thumbnail"))


def from_source_info(info: dict[str, Any], url: str) -> TrackRecord:
    """Construye la ficha combinando ambos orígenes, con el estructurado primero."""
    raw_title = _clean(info.get("title")) or url
    notes: list[str] = []

    structured_title = _clean(info.get("track"))
    structured_artist = artist_from(info)
    album = _clean(info.get("album"))
    year = year_from(info)

    if structured_title and structured_artist:
        # La plataforma ya sabe qué es cada cosa; no hay nada que deducir.
        title = structured_title
        artist = structured_artist
        needs_review = False
        notes.append("metadata musical de la fuente")
    else:
        parsed = parse_title(raw_title, uploader=info.get("uploader") or info.get("channel"))
        title = structured_title or parsed.title
        artist = structured_artist or parsed.artist
        needs_review = parsed.needs_review and not structured_artist
        notes.extend(parsed.notes)
        if structured_title or structured_artist:
            notes.append("metadata parcial de la fuente")

    record = TrackRecord(
        url=_clean(info.get("webpage_url")) or url,
        title=title,
        artist=artist,
        album=album,
        year=year,
        source_id=_clean(info.get("id")),
        source_title=raw_title,
        source_uploader=_clean(info.get("uploader") or info.get("channel")),
        source_bitrate=round(info["abr"]) if info.get("abr") else None,
        needs_review=needs_review,
        notes=notes,
    )
    # Solo se juzgan los campos de los que esta fase es responsable. La duración
    # llega después, de ffprobe, y darla por ausente aquí marcaría todo en ámbar.
    if not record.artist or not record.album or not record.year:
        record.needs_review = True
    return record
