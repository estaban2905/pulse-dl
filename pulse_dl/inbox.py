"""La bandeja: lo que hay en `audio/` y la API todavía no tiene.

Sustituye al historial en sqlite. La diferencia no es de implementación, es de
diseño: **antes había dos listas de pistas y ahora hay una**. Qué existe lo dice
la API; qué falta por subir se deduce mirando la carpeta. Nada que sincronizar,
así que nada que se pueda desincronizar.

Es la corrección de la clase de fallo que obligaba a mantener `library`,
`backfill`, `discard` y media `sync`: cinco módulos cuyo único cometido era
reconciliar dos censos que nunca debieron ser dos. Cuando la API se caía, el
censo local seguía vivo y contradiciéndola, y publicar reenviaba gigabytes de
audio que ya estaban subidos.

Lo único que sí es estado local legítimo son los **borradores**: lo que escribes
a mano en la mesa de revisión antes de subir. No es un censo paralelo —solo
existe para lo que aún no se ha subido, y se descarta en cuanto la pista entra
en la API—, sino un formulario a medio rellenar que sobrevive a cerrar la app.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from .catalog import Catalog, resolve
from .config import Settings
from .models import TrackRecord, find_cover
from .probe import probe
from .titles import parse_title

AUDIO_EXTENSIONS = (".mp3", ".m4a", ".opus", ".ogg", ".flac")

# Lo que el usuario puede corregir a mano y no se puede deducir del archivo.
DRAFT_FIELDS = ("title", "artist", "album", "year", "selected")


class Drafts:
    """Ediciones manuales de las pistas que aún no se han subido.

    Se guarda junto al audio, indexado por nombre de archivo: es lo único que
    identifica una pista antes de que la API le dé un slug. Una entrada deja de
    tener sentido en cuanto su archivo desaparece, así que `prune` las retira.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, dict] = {}
        if path.is_file():
            try:
                cargado = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(cargado, dict):
                    self._data = {k: v for k, v in cargado.items() if isinstance(v, dict)}
            except (json.JSONDecodeError, OSError):
                # Un borrador ilegible no vale una sesión perdida: se empieza de
                # cero, que como mucho cuesta volver a teclear lo no subido.
                self._data = {}

    def apply(self, record: TrackRecord) -> TrackRecord:
        """Vuelca sobre la ficha lo que se editó a mano en una sesión anterior."""
        guardado = self._data.get(record.file_name)
        if not guardado:
            return record
        for campo in DRAFT_FIELDS:
            if campo in guardado:
                setattr(record, campo, guardado[campo])
        record.needs_review = bool(record.missing_fields())
        return record

    def remember(self, records: Iterable[TrackRecord]) -> None:
        for record in records:
            if not record.file_name:
                continue
            self._data[record.file_name] = {
                "title": record.title,
                "artist": record.artist,
                "album": record.album,
                "year": record.year,
                "selected": record.selected,
            }

    def prune(self, existing: Iterable[str]) -> None:
        """Olvida los borradores cuyo archivo ya no está —subido o borrado."""
        vivos = set(existing)
        self._data = {k: v for k, v in self._data.items() if k in vivos}

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except OSError:
            pass


def _record_for(archivo: Path, covers_dir: Path | None) -> TrackRecord:
    """Reconstruye la ficha de un archivo suelto.

    El nombre lo escribió pulse-dl como «Artista - Título», y la duración y el
    bitrate se vuelven a medir sobre el archivo, que es la fuente honesta: un
    dato copiado de un registro anterior puede describir a otro archivo.
    """
    interpretado = parse_title(archivo.stem)
    return TrackRecord(
        url=f"local://{archivo.name}",
        title=interpretado.title,
        artist=interpretado.artist,
        file_name=archivo.name,
        file_path=archivo,
    )


def scan(settings: Settings, catalog: Catalog, *, drafts: Drafts | None = None) -> list[TrackRecord]:
    """Las pistas de `audio/` que la API todavía no tiene.

    El catálogo es obligatorio y no admite `None`: sin saber qué hay publicado no
    se puede responder «qué falta», y responder «todas» es justo el error que
    reenviaba la biblioteca entera.

    El orden de los dos pasos es lo que hace esto viable. Medir con ffprobe
    cuesta un proceso por archivo, así que medirlo todo y descartar después
    significaba lanzar cientos de procesos para acabar quedándose con dos: la
    ventana se congelaba durante minutos. Identificar sale del nombre del
    archivo y es gratis, así que primero se descarta contra la API y solo se
    mide lo que de verdad va a subir.
    """
    if not settings.audio_dir.is_dir():
        return []

    borradores = drafts if drafts is not None else Drafts(settings.drafts_path)
    covers_dir = settings.covers_dir

    # Paso 1 · identificar y descartar. Sin tocar el contenido de los archivos.
    pendientes: list[TrackRecord] = []
    for archivo in sorted(settings.audio_dir.glob("*.*")):
        if archivo.suffix.lower() not in AUDIO_EXTENSIONS:
            continue

        record = borradores.apply(_record_for(archivo, covers_dir))

        # `resolve` tolera acentos, mayúsculas y el orden cruzado, así que
        # reconoce lo subido aunque el nombre del archivo no coincida carácter a
        # carácter con lo que guardó la API.
        if resolve(record, catalog) is None:
            pendientes.append(record)

    # Paso 2 · medir, solo lo que se queda.
    for record in pendientes:
        try:
            medido = record.with_audio_info(probe(Path(record.file_path)))
            medido.notes = record.notes
            medido.cover_path = record.cover_path
            record.duration = medido.duration
            record.bitrate = medido.bitrate
            record.codec = medido.codec
            record.size_bytes = medido.size_bytes
        except (RuntimeError, OSError) as error:
            record.notes.append(f"no se pudo medir: {error}")

        record.cover_path = find_cover(record.album, covers_dir)
        record.needs_review = bool(record.missing_fields())

    return pendientes


def adoptar_portadas(records: list[TrackRecord], covers_dir: Path | None) -> int:
    """Apunta en cada ficha la portada de su disco si está en `covers/`.

    `cover_path` solo se rellena cuando `enrich` llega a descargarla, así que
    una ficha puede tener la carátula al lado y no saberlo. Sin esto, el panel
    de detalle la enseña vacía aunque el archivo esté ahí.
    """
    adoptadas = 0
    for record in records:
        if record.cover_path and Path(record.cover_path).is_file():
            continue
        encontrada = find_cover(record.album, covers_dir)
        if encontrada:
            record.cover_path = encontrada
            adoptadas += 1
    return adoptadas


def summary(pendientes: list[TrackRecord], catalog: Catalog) -> str:
    """Una línea que dice de dónde sale cada número, para que cuadren a la vista."""
    listas = sum(1 for r in pendientes if not r.missing_fields())
    faltan = len(pendientes) - listas
    partes = [catalog.summary, f"{len(pendientes)} por subir"]
    if pendientes:
        detalle = f"{listas} listas"
        if faltan:
            detalle += f" · {faltan} a medias"
        partes.append(detalle)
    return " · ".join(partes)
