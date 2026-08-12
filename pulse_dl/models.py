"""Entidades que viajan entre el motor, la mesa de trabajo y la API."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .titles import slugify


def derive_slug(artist: str | None, name: str | None) -> str:
    """Slug de una pista o un álbum, con el artista por delante.

    Sin el artista, dos canciones distintas que se llamen igual —«Yellow» de
    Coldplay y la de cualquier otro grupo— producen el mismo slug. Como en
    Postgres el slug es único global, la segunda importación no crearía una
    pista nueva: **sustituiría** a la primera, apuntándola a otro archivo y sin
    un solo error por consola.

    El artista va delante para que las pistas del mismo artista queden juntas al
    ordenar, que es como se leen los listados.
    """
    base = slugify(name) if name else ""
    prefijo = slugify(artist) if artist else ""
    if not prefijo:
        return base or "pista"
    return f"{prefijo}-{base}" if base else prefijo


# Lo que sabemos servir como portada. El orden es el de preferencia cuando hay
# más de un archivo para el mismo disco.
COVER_EXTENSIONS = ("jpg", "jpeg", "png", "webp")


def cover_path_for(album: str | None, covers_dir: Path, extension: str = "jpg") -> Path | None:
    """Dónde escribir la portada de un álbum. La comparten todas sus pistas.

    Se nombra por título de álbum, no por el slug de la pista ni por el del
    álbum: así renombrar slugs no deja huérfano el archivo, y las pistas de un
    mismo disco se reconocen la portada entre ellas sin volver a descargarla.
    """
    return covers_dir / f"{slugify(album)}.{extension}" if album else None


def find_cover(album: str | None, covers_dir: Path | None) -> Path | None:
    """La portada de ese disco que ya esté en disco, sea cual sea su formato.

    Buscar solo `.jpg` daba por descalzados discos cuya carátula llegó en otro
    formato —el de Currents es `.webp`—, y volver a descargarla no arreglaba
    nada porque se guardaba con el mismo nombre.
    """
    if not album or not covers_dir:
        return None
    for extension in COVER_EXTENSIONS:
        candidata = cover_path_for(album, covers_dir, extension)
        if candidata and candidata.is_file():
            return candidata
    return None


@dataclass
class TrackRecord:
    """Una pista descargada, tal como viajará a la API.

    Los campos que la fuente no puede aportar —álbum, año, portada— nacen
    vacíos a propósito: se rellenan en la mesa de revisión antes de exportar.
    """

    url: str
    title: str
    artist: str | None = None
    album: str | None = None
    year: int | None = None
    duration: int = 0
    bitrate: int | None = None
    codec: str | None = None
    file_name: str = ""
    file_path: Path | None = None
    cover_path: Path | None = None
    source_id: str | None = None
    source_title: str | None = None
    source_uploader: str | None = None
    source_bitrate: int | None = None
    size_bytes: int = 0
    selected: bool = True
    needs_review: bool = False
    notes: list[str] = field(default_factory=list)
    # Slug con el que la pista ya está publicada en Pulse. Manda sobre el
    # derivado del título: una vez publicada, el slug es su identidad y
    # corregir el nombre no debe convertirla en una pista distinta.
    catalog_slug: str | None = None

    @property
    def artist_slug(self) -> str | None:
        return slugify(self.artist) if self.artist else None

    @property
    def album_slug(self) -> str | None:
        return derive_slug(self.artist, self.album) if self.album else None

    @property
    def slug(self) -> str:
        return self.catalog_slug or derive_slug(self.artist, self.title)

    def missing_fields(self) -> list[str]:
        """Campos que Pulse necesita y que aún están vacíos."""
        missing = []
        if not self.artist:
            missing.append("artista")
        if not self.album:
            missing.append("álbum")
        if not self.year:
            missing.append("año")
        if not self.duration:
            missing.append("duración")
        return missing

    def is_exportable(self) -> bool:
        """Solo exigimos lo que rompería el catálogo si faltara."""
        return bool(self.artist and self.title and self.duration and self.file_name)

    def with_audio_info(self, info: Any) -> "TrackRecord":
        return replace(
            self,
            duration=info.duration,
            bitrate=info.bitrate,
            codec=(info.codec or "").upper() or None,
            size_bytes=info.size_bytes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "slug": self.slug,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "year": self.year,
            "duration": self.duration,
            "bitrate": self.bitrate,
            "codec": self.codec,
            "fileName": self.file_name,
            # La ruta permite a la interfaz mostrar la portada y abrir la carpeta.
            "filePath": str(self.file_path) if self.file_path else None,
            "sourceId": self.source_id,
            "sourceUploader": self.source_uploader,
            "sourceBitrate": self.source_bitrate,
            "sizeBytes": self.size_bytes,
            "needsReview": self.needs_review,
            "notes": list(self.notes),
        }


@dataclass
class QueueItem:
    """Estado vivo de una URL dentro de la cola."""

    index: int
    url: str
    stage: str = "esperando"
    percent: float | None = None
    speed: float | None = None
    eta: int | None = None
    error: str | None = None
    record: TrackRecord | None = None
