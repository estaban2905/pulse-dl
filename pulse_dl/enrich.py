"""Relleno de los huecos que la fuente no aporta: álbum, año y portada.

Orden de prioridad, de más fiable a menos:

1. Lo que ya trae la ficha (capa 0: metadata musical de la plataforma).
2. El catálogo de Pulse (capa 0.5): lo que tú ya curaste a mano vale más que
   una búsqueda por nombre, y consultarlo no cuesta ni una petición de red.
3. MusicBrainz (capa 1), consultado solo para lo que siga vacío.
4. La mesa de revisión, donde el usuario corrige a mano.

Nunca se sobrescribe un dato existente con uno consultado: si la plataforma dijo
que el álbum es X, esa afirmación es más específica que una búsqueda por nombre.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .catalog import Catalog, canonicalise
from .models import TrackRecord
from .models import cover_path_for as _cover_path_for
from .musicbrainz import Client, LookupUnavailable, Match


@dataclass
class EnrichReport:
    """Qué se pudo completar y qué no."""

    completed: int = 0
    partial: int = 0
    not_found: int = 0
    unavailable: int = 0
    covers: int = 0
    # Consultas que el catálogo hizo innecesarias. A una petición por segundo,
    # es el ahorro más visible de toda la fase.
    from_catalog: int = 0

    @property
    def summary(self) -> str:
        parts = [f"{self.completed} completadas"]
        if self.partial:
            parts.append(f"{self.partial} parciales")
        if self.not_found:
            parts.append(f"{self.not_found} sin coincidencia")
        if self.unavailable:
            parts.append(f"{self.unavailable} sin poder consultar")
        if self.covers:
            parts.append(f"{self.covers} portadas")
        if self.from_catalog:
            parts.append(f"{self.from_catalog} resueltas por el catálogo")
        return " · ".join(parts)


# Vive en models junto a la derivación de slugs, que es la misma familia de
# «cómo se llaman las cosas», y así publish y readiness pueden usarla sin
# arrastrar todo este módulo.
cover_path_for = _cover_path_for


def _cover_ready(record: TrackRecord, covers_dir: Path) -> bool:
    """True si la portada de esta pista ya está en disco.

    Se comprueba el archivo, no solo el campo: varias pistas del mismo disco
    comparten carátula, así que la segunda no necesita volver a descargarla.
    """
    if record.cover_path and Path(record.cover_path).is_file():
        return True
    if not record.album:
        return False
    destino = cover_path_for(record.album, covers_dir)
    if destino.is_file():
        # Ya estaba de una tanda anterior: se adopta sin consultar nada.
        record.cover_path = destino
        return True
    return False


def needs_lookup(
    record: TrackRecord,
    covers_dir: Path | None = None,
    catalog: Catalog | None = None,
) -> bool:
    """¿Le falta algo a esta pista que MusicBrainz pueda aportar?

    Único criterio, compartido por el motor y la interfaz. Tenerlo duplicado
    hacía que la ventana descartara pistas que el motor sí habría consultado.

    Con catálogo hay un caso más que no hace falta consultar: el disco ya tiene
    portada publicada en Pulse. Bajarla otra vez daría el mismo archivo.
    """
    if not record.artist or not record.title:
        return False
    if not record.album or not record.year:
        return True
    if catalog is not None and catalog.has_cover(record.artist, record.album):
        return False
    return covers_dir is not None and not _cover_ready(record, covers_dir)


def apply_match(record: TrackRecord, match: Match) -> list[str]:
    """Vuelca lo que falte del resultado a la ficha. Devuelve qué se rellenó."""
    filled: list[str] = []

    if not record.album and match.album:
        record.album = match.album
        filled.append("álbum")
    if not record.year and match.year:
        record.year = match.year
        filled.append("año")
    if not record.artist and match.artist:
        record.artist = match.artist
        filled.append("artista")

    return filled


def enrich(
    records: list[TrackRecord],
    *,
    covers_dir: Path | None = None,
    client: Client | None = None,
    catalog: Catalog | None = None,
    on_progress: Callable[[int, TrackRecord, str], None] | None = None,
) -> EnrichReport:
    """Completa las fichas que lo necesiten. Una consulta fallida no detiene el resto."""
    client = client or Client()
    report = EnrichReport()

    for index, record in enumerate(records, start=1):
        # El catálogo primero: es gratis, es lo que tú ya curaste, y todo lo que
        # aporte deja de tener que preguntarse por red.
        pendiente_antes = needs_lookup(record, covers_dir)
        aportes = canonicalise(record, catalog)
        resuelta_por_catalogo = (
            bool(aportes)
            and pendiente_antes
            and not needs_lookup(record, covers_dir, catalog)
        )
        if resuelta_por_catalogo:
            report.from_catalog += 1

        # La portada cuenta como dato pendiente. Sin esto, una pista que llega
        # con álbum y año desde la plataforma se daba por completa y se saltaba
        # la consulta, quedándose para siempre sin carátula.
        if not needs_lookup(record, covers_dir, catalog):
            if record.artist and record.album and record.year:
                report.completed += 1
            else:
                report.not_found += 1
            if on_progress:
                estado = "resuelta por el catálogo" if resuelta_por_catalogo else "sin consultar"
                on_progress(index, record, estado)
            continue

        try:
            match = client.search(record.artist, record.title)
        except LookupUnavailable as error:
            record.notes.append(str(error))
            record.needs_review = True
            report.unavailable += 1
            if on_progress:
                on_progress(index, record, "no se pudo consultar")
            continue

        if match is None:
            record.notes.append("sin coincidencia en MusicBrainz")
            record.needs_review = True
            report.not_found += 1
            if on_progress:
                on_progress(index, record, "sin coincidencia")
            continue

        filled = apply_match(record, match)
        if filled:
            record.notes.append(f"MusicBrainz aportó: {', '.join(filled)}")

        # MusicBrainz puede haber aportado el álbum justo ahora; si ese disco ya
        # tiene portada en Pulse, descargarla daría el mismo archivo.
        ya_publicada = catalog is not None and catalog.has_cover(record.artist, record.album)

        if covers_dir and match.release_group_id and record.album and not ya_publicada:
            destination = cover_path_for(record.album, covers_dir)
            if destination.exists() or client.cover(match, destination):
                record.cover_path = destination
                report.covers += 1

        if record.album and record.year:
            record.needs_review = bool(record.missing_fields())
            report.completed += 1
            state = "completada"
        else:
            record.needs_review = True
            report.partial += 1
            state = "parcial"

        if on_progress:
            on_progress(index, record, state)

    return report
