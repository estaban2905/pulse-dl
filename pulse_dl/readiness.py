"""¿Está esta pista lista para publicarse en Pulse?

Es la comprobación que hace `npm run import -- --dry-run`, pero aquí, sin
necesidad de Node ni de que la base esté levantada. Sirve para dos cosas: que la
mesa de revisión pueda decirte qué falta antes de exportar, y que exportar deje
de ser un salto a ciegas.

Dos niveles, porque no todo lo que falta pesa igual:

  · **bloquea** — el importador la descartaría. La pista no entra.
  · **incompleta** — entra, pero degradada: le falta el álbum o el año, así que
    se publica como «Sin clasificar» y con año 0. Es de donde salen las pistas
    sin clasificar del catálogo.

La portada no cuenta para ninguno de los dos: si falta, la pista entra igual y
se ve en el panel de detalle. Ver `check`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .catalog import Catalog
from .models import TrackRecord, find_cover

# Los que acepta el esquema de Pulse. Cualquier otro se descarta al importar.
CODECS = ("MP3", "AAC", "FLAC")


def has_cover(
    record: TrackRecord,
    covers_dir: Path | None = None,
    catalog: Catalog | None = None,
) -> bool:
    """¿Tendrá portada este disco una vez publicado?

    Tres sitios, porque la pregunta no es «¿lo dice la ficha?» sino «¿acabará
    con carátula?»:

    1. La ficha, cuando `enrich` acaba de descargarla.
    2. El archivo en `covers/`, que puede estar de una tanda anterior aunque
       esta ficha no lo sepa.
    3. El catálogo: si el disco ya está publicado con portada, el importador no
       la pisa —solo escribe `coverUrl` cuando trae una nueva—, así que no falta
       nada.
    """
    if record.cover_path and Path(record.cover_path).is_file():
        return True

    if find_cover(record.album, covers_dir):
        return True

    return bool(catalog and catalog.has_cover(record.artist, record.album))


@dataclass(frozen=True)
class Verdict:
    """Qué le pasa a una pista concreta."""

    record: TrackRecord
    blocking: tuple[str, ...] = ()
    incomplete: tuple[str, ...] = ()

    @property
    def publishable(self) -> bool:
        return not self.blocking

    @property
    def ready(self) -> bool:
        """Completa de verdad: entra y entra bien."""
        return not self.blocking and not self.incomplete

    @property
    def summary(self) -> str:
        if self.blocking:
            return "no entra: " + ", ".join(self.blocking)
        if self.incomplete:
            return "entra sin " + ", ".join(self.incomplete)
        return "lista"


@dataclass
class Report:
    """El resultado de revisar una tanda entera."""

    verdicts: list[Verdict] = field(default_factory=list)

    @property
    def ready(self) -> list[Verdict]:
        return [v for v in self.verdicts if v.ready]

    @property
    def incomplete(self) -> list[Verdict]:
        return [v for v in self.verdicts if v.publishable and v.incomplete]

    @property
    def blocked(self) -> list[Verdict]:
        return [v for v in self.verdicts if not v.publishable]

    @property
    def summary(self) -> str:
        partes = [f"{len(self.ready)} listas"]
        if self.incomplete:
            partes.append(f"{len(self.incomplete)} incompletas")
        if self.blocked:
            partes.append(f"{len(self.blocked)} no entrarían")
        return " · ".join(partes)


def check(
    record: TrackRecord,
    audio_dir: Path | None = None,
    catalog: Catalog | None = None,
) -> Verdict:
    """Revisa una pista con las mismas reglas que aplica el importador."""
    blocking: list[str] = []
    incomplete: list[str] = []

    if not record.artist:
        blocking.append("artista")
    if not record.title:
        blocking.append("título")
    if not record.duration:
        blocking.append("duración")

    if not record.file_name:
        blocking.append("archivo")
    else:
        # El importador busca el archivo en la carpeta, no en la ruta guardada:
        # una pista movida a mano existe en el historial y no en el manifiesto.
        destino = (audio_dir / record.file_name) if audio_dir else record.file_path
        if destino is None or not Path(destino).is_file():
            blocking.append("el archivo no está")

    codec = (record.codec or "MP3").upper()
    if codec not in CODECS:
        blocking.append(f"códec {codec}")

    # El mismo par que mira la API, y solo ese. Antes aquí se exigía además
    # portada, así que esta mesa decía «incompleta» de pistas que la API iba a
    # publicar sin problema: dos jueces para una sola pregunta, y los números de
    # la ventana no cuadraban nunca con los del catálogo. Si la portada falta,
    # se ve en el panel de detalle; no es motivo para quedarse fuera.
    if not record.album:
        incomplete.append("álbum")
    if not record.year:
        incomplete.append("año")

    return Verdict(record, tuple(blocking), tuple(incomplete))


def review(
    records: list[TrackRecord],
    audio_dir: Path | None = None,
    catalog: Catalog | None = None,
) -> Report:
    """Revisa una lista entera. Solo mira lo seleccionado, como el manifiesto."""
    return Report([check(r, audio_dir, catalog) for r in records if r.selected])
