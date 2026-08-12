"""Descarta lo descargado que no quieres publicar.

Bajar por lotes deja siempre restos: la versión en directo que no era, el
mashup que se coló en una lista, la pista repetida con otro título. Sin una
forma de tirarlos, la carpeta crece y cada revisión obliga a esquivarlos otra
vez.

Regla que lo hace seguro: **solo se puede descartar lo que no está publicado**.
Si una pista ya está en el catálogo, borrarla aquí dejaría a Pulse sirviendo un
archivo que ya no tienes, así que se rechaza; para eso está despublicar.

Borra el audio, la fila del historial y la portada **solo si ningún otro disco
la usa** — las carátulas se comparten entre las pistas de un mismo álbum.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import inbox
from .catalog import Catalog, resolve
from .config import Settings
from .models import TrackRecord, find_cover


@dataclass
class DiscardReport:
    discarded: list[str] = field(default_factory=list)
    covers: int = 0
    protected: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        partes = [f"{len(self.discarded)} descartadas"]
        if self.covers:
            partes.append(f"{self.covers} portadas")
        if self.protected:
            partes.append(f"{len(self.protected)} protegidas por estar publicadas")
        if self.failed:
            partes.append(f"{len(self.failed)} con error")
        return " · ".join(partes)


def discardable(records: list[TrackRecord], catalog: Catalog | None) -> list[TrackRecord]:
    """Lo que aún no está en el catálogo, y por tanto se puede tirar."""
    if not catalog:
        return []
    return [r for r in records if resolve(r, catalog) is None]


def _cover_in_use(album: str | None, quedan: list[TrackRecord]) -> bool:
    """¿Le sigue haciendo falta esta portada a alguna pista que se queda?"""
    if not album:
        return False
    return any(r.album == album for r in quedan)


def run(
    records: list[TrackRecord],
    settings: Settings,
    catalog: Catalog | None,
    *,
    remaining: list[TrackRecord] | None = None,
    dry_run: bool = False,
) -> DiscardReport:
    """Borra de la carpeta las pistas indicadas.

    Solo se borra lo que la API no tiene: descartar algo publicado dejaría el
    catálogo apuntando a un archivo que ya no está. Y como el único registro es
    la propia carpeta, borrar el archivo es todo lo que hay que hacer.
    """
    report = DiscardReport()
    if not catalog:
        return report

    # Por slug, no por identidad de objeto: dos fichas de la misma pista pueden
    # ser instancias distintas, y compararlas con `is` daba siempre «alguien más
    # la usa», que dejaba portadas huérfanas sin borrar.
    #
    # `remaining` son las fichas que quien llama tiene a la vista, y hacen falta
    # porque el álbum no se puede deducir del nombre del archivo: sin ellas, un
    # disco entero parecería quedarse sin pistas y perdería su carátula. El
    # escaneo es el respaldo para quien no las tenga.
    objetivo = {r.slug for r in records}
    a_salvo = remaining if remaining is not None else inbox.scan(settings, catalog)
    quedan = [r for r in a_salvo if r.slug not in objetivo]

    for record in records:
        etiqueta = f"{record.artist or '?'} — {record.title}"
        if resolve(record, catalog) is not None:
            report.protected.append(etiqueta)
            continue
        if dry_run:
            report.discarded.append(etiqueta)
            continue

        try:
            if record.file_path:
                Path(record.file_path).unlink(missing_ok=True)
        except OSError as error:
            report.failed.append((etiqueta, str(error)))
            continue

        report.discarded.append(etiqueta)

        # La portada solo se va si no la comparte nadie que se quede.
        if not _cover_in_use(record.album, quedan):
            portada = find_cover(record.album, settings.covers_dir)
            if portada:
                try:
                    portada.unlink(missing_ok=True)
                    report.covers += 1
                except OSError:
                    pass

    return report
