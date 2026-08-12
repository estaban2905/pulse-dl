"""Orquestación del lote: cola, concurrencia y aislamiento de errores.

Regla central: una URL rota no detiene la lista. Cada elemento vive su propio
ciclo y su fallo se registra como resultado, no como excepción que se propaga.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .catalog import Catalog
from .config import Settings
from .download import AlreadyPublished, DownloadFailed, download, expand
from .urls import is_playlist
from .events import Event, Progress, Stage
from .models import TrackRecord
from .probe import probe

EventSink = Callable[[Event], None]


@dataclass
class Outcome:
    """Cómo terminó una URL concreta. Distingue omitir de fallar."""

    url: str
    status: Stage
    detail: str = ""
    record: TrackRecord | None = None


@dataclass
class BatchResult:
    """Resumen de un lote terminado."""

    records: list[TrackRecord] = field(default_factory=list)
    failures: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        parts = [f"{len(self.records)} completadas"]
        if self.failures:
            parts.append(f"{len(self.failures)} con error")
        if self.skipped:
            parts.append(f"{len(self.skipped)} omitidas")
        return " · ".join(parts)


class Batch:
    """Procesa un conjunto de URLs emitiendo eventos por el camino."""

    def __init__(
        self,
        settings: Settings,
        sink: EventSink | None = None,
        catalog: Catalog | None = None,
    ) -> None:
        self.settings = settings
        self.catalog = catalog
        self._sink = sink or (lambda event: None)
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._cancelled.set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _emit(self, event: Event) -> None:
        with self._lock:
            self._sink(event)

    def prepare(self, urls: Iterable[str]) -> list[str]:
        """Expande listas de reproducción si procede.

        Una URL que **es** una lista se expande siempre, sin necesidad de
        activar nada: pegar el enlace de un álbum y que baje una sola canción no
        es lo que nadie espera. Un vídeo que arrastra el `list=` de donde se
        copió no se toca salvo que se pida a propósito, porque ahí lo que se
        pedía era esa canción y no el disco entero.
        """
        prepared: list[str] = []
        for url in urls:
            if not (self.settings.expand_playlists or is_playlist(url)):
                prepared.append(url)
                continue
            try:
                items = expand(url, self.settings)
            except DownloadFailed as error:
                self._emit(Event(kind="aviso", url=url, message=str(error)))
                prepared.append(url)
                continue
            if len(items) > 1:
                # Las URLs viajan en el evento, no solo su número: quien pinta
                # la cola creó una fila para la lista y necesita cambiarla por
                # las de sus canciones. Sin esto, los avisos de progreso llegan
                # con URLs que esa fila no conoce, se descartan en silencio y la
                # lista se queda en «esperando» para siempre.
                self._emit(
                    Event(
                        kind="expandida",
                        url=url,
                        message=f"la lista contiene {len(items)} elementos",
                        payload={"urls": list(items)},
                    )
                )
            prepared.extend(items)
        return prepared

    def _process_one(self, index: int, url: str) -> "Outcome":
        if self._cancelled.is_set():
            self._emit(Event(kind="estado", index=index, url=url, stage=Stage.SKIPPED))
            return Outcome(url=url, status=Stage.SKIPPED, detail="cancelado")

        def stage(name: str) -> None:
            self._emit(Event(kind="estado", index=index, url=url, message=name))

        def progress(snapshot: Progress) -> None:
            if self._cancelled.is_set():
                raise DownloadFailed("cancelado por el usuario")
            self._emit(
                Event(
                    kind="progreso",
                    index=index,
                    url=url,
                    stage=Stage.DOWNLOADING,
                    payload=snapshot.to_dict(),
                )
            )

        try:
            record = download(
                url, self.settings, on_progress=progress, on_stage=stage,
                catalog=self.catalog,
            )
        except AlreadyPublished as error:
            # Se omite igual que un archivo ya presente, pero el motivo es otro
            # y merece decirse tal cual: no está en disco, está en Pulse.
            self._emit(
                Event(kind="estado", index=index, url=url, stage=Stage.SKIPPED,
                      message=str(error))
            )
            return Outcome(url=url, status=Stage.SKIPPED, detail=str(error))
        except FileExistsError as error:
            self._emit(
                Event(
                    kind="estado",
                    index=index,
                    url=url,
                    stage=Stage.SKIPPED,
                    message=f"ya existe: {error}",
                )
            )
            return Outcome(url=url, status=Stage.SKIPPED, detail=f"ya existe: {error}")
        except (DownloadFailed, OSError) as error:
            self._emit(
                Event(
                    kind="estado",
                    index=index,
                    url=url,
                    stage=Stage.FAILED,
                    message=str(error),
                )
            )
            return Outcome(url=url, status=Stage.FAILED, detail=str(error))

        self._emit(Event(kind="estado", index=index, url=url, stage=Stage.PROBING))
        try:
            record = record.with_audio_info(probe(record.file_path))
        except (RuntimeError, OSError) as error:
            # El audio existe; solo nos quedamos sin sus características.
            record.notes.append(f"ffprobe falló: {error}")
            record.needs_review = True

        if record.missing_fields():
            record.needs_review = True

        self._emit(
            Event(
                kind="estado",
                index=index,
                url=url,
                stage=Stage.DONE,
                title=record.title,
                payload=record.to_dict(),
            )
        )
        return Outcome(url=url, status=Stage.DONE, record=record)

    def run(self, urls: Iterable[str]) -> BatchResult:
        """Ejecuta el lote completo y devuelve el resumen."""
        prepared = self.prepare(urls)
        result = BatchResult()

        for index, url in enumerate(prepared, start=1):
            self._emit(Event(kind="estado", index=index, url=url, stage=Stage.QUEUED))

        workers = max(1, min(self.settings.concurrency, 4))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(
                pool.map(
                    lambda pair: self._process_one(*pair),
                    enumerate(prepared, start=1),
                )
            )

        for outcome in outcomes:
            if outcome.status is Stage.DONE and outcome.record is not None:
                result.records.append(outcome.record)
            elif outcome.status is Stage.SKIPPED:
                result.skipped.append((outcome.url, outcome.detail))
            else:
                result.failures.append((outcome.url, outcome.detail))

        self._emit(
            Event(
                kind="resumen",
                message=result.summary,
                payload={
                    "completadas": len(result.records),
                    "errores": len(result.failures),
                    "omitidas": len(result.skipped),
                },
            )
        )
        return result
