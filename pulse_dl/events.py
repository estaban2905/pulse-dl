"""Eventos que el motor emite hacia quien lo esté observando.

El CLI los serializa como JSON por línea; la UI los consume como objetos. Al
existir un único vocabulario, añadir una interfaz nueva no obliga a tocar el
motor.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Stage(str, Enum):
    """Fases por las que pasa cada entrada de la cola."""

    QUEUED = "esperando"
    FETCHING_INFO = "obteniendo información"
    DOWNLOADING = "descargando"
    CONVERTING = "convirtiendo"
    PROBING = "verificando"
    DONE = "completado"
    FAILED = "error"
    SKIPPED = "omitido"


@dataclass
class Event:
    """Un cambio de estado de una entrada, o del lote entero."""

    kind: str
    index: int | None = None
    url: str | None = None
    stage: Stage | None = None
    title: str | None = None
    message: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.stage is not None:
            data["stage"] = self.stage.value
        return {k: v for k, v in data.items() if v not in (None, {}, [])}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


@dataclass
class Progress:
    """Instantánea de avance de una descarga en curso."""

    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None

    @property
    def percent(self) -> float | None:
        if not self.total_bytes:
            return None
        return min(100.0, self.downloaded_bytes * 100.0 / self.total_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "downloadedBytes": self.downloaded_bytes,
            "totalBytes": self.total_bytes,
            "speed": self.speed,
            "eta": self.eta,
            "percent": self.percent,
        }
