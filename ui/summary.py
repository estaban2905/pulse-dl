"""Barra de resumen: en qué estado está la tanda, de un vistazo.

Antes esto era una línea de texto en el pie («12/15 listas · ⚠ 3 necesitan
revisión»). El problema no era la información, era tener que leerla: con
cuarenta filas en pantalla, un número perdido entre botones no se mira.

Cada casilla es una pregunta que te haces antes de exportar, y responde con el
color del estado además del número, para que se vea sin leer.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui import theme


class Stat(QWidget):
    """Una casilla: número grande, etiqueta pequeña, color de estado."""

    def __init__(self, label: str, color: str = theme.INK, tooltip: str = "") -> None:
        super().__init__()
        self._color = color

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 9)
        layout.setSpacing(0)

        self.value = QLabel("—")
        self.value.setStyleSheet(
            f"color: {color}; font-size: 21px; font-weight: 600;"
        )
        layout.addWidget(self.value)

        self.label = QLabel(label)
        self.label.setStyleSheet(theme.LABEL_SECTION)
        layout.addWidget(self.label)

        if tooltip:
            self.setToolTip(tooltip)

    def set(self, value: int, *, dim_when_zero: bool = True) -> None:
        self.value.setText(str(value))
        # Un cero no es una alarma: se apaga para que solo destaque lo que la hay.
        apagado = dim_when_zero and value == 0
        color = theme.MUTED if apagado else self._color
        self.value.setStyleSheet(f"color: {color}; font-size: 21px; font-weight: 600;")


class SummaryBar(QFrame):
    """Las cuatro cifras que deciden si merece la pena exportar ya."""

    def __init__(self) -> None:
        super().__init__()
        self.setStyleSheet(theme.CARD)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 14, 4)
        layout.setSpacing(0)

        self.total = Stat("en la tanda", theme.INK,
                          "Pistas descargadas o cargadas de la biblioteca.")
        # Álbum y año, y nada más: es el mismo par que mira la API. La portada
        # se quitó de la cuenta a propósito —falta una y la pista entra igual—,
        # pero el texto siguió prometiéndola, así que la barra parecía no
        # responder a las carátulas que la consulta acababa de descargar.
        self.ready = Stat("listas", theme.OK,
                          "Entran completas: con álbum y año.")
        self.incomplete = Stat("incompletas", theme.WARN,
                               "Les falta el álbum o el año, así que entran\n"
                               "degradadas: «Sin clasificar» y año 0.\n"
                               "Complétalas en la tabla.")
        self.blocked = Stat("no entran", theme.FAIL,
                            "El importador las descartaría: sin artista,\n"
                            "sin duración o sin el archivo en la carpeta.")

        for casilla in (self.total, self.ready, self.incomplete, self.blocked):
            layout.addWidget(casilla)
            separador = QFrame()
            separador.setFrameShape(QFrame.VLine)
            separador.setStyleSheet(f"color: {theme.BORDER};")
            layout.addWidget(separador)

        layout.addStretch(1)

        # Estado del catálogo: sin él, el motor no puede evitar duplicados ni
        # ahorrarse consultas, y conviene que se vea que falta.
        self.catalog = QLabel("")
        self.catalog.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.catalog.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px;")
        layout.addWidget(self.catalog)

    def show_report(self, report) -> None:
        self.total.set(len(report.verdicts), dim_when_zero=False)
        self.ready.set(len(report.ready), dim_when_zero=False)
        self.incomplete.set(len(report.incomplete))
        self.blocked.set(len(report.blocked))

    def show_catalog(self, texto: str) -> None:
        self.catalog.setText(texto)
