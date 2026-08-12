"""Panel lateral con el detalle de la pista seleccionada.

La tabla responde a «qué hay»; este panel responde a «qué se consiguió»:
la portada encontrada, de dónde salió cada dato y si la conversión mereció
la pena respecto del original.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from pulse_dl.models import TrackRecord
from ui import theme

_COVER_SIDE = 190


def _format_duration(seconds: int) -> str:
    if not seconds:
        return "—"
    return f"{seconds // 60}:{seconds % 60:02d}"


def _format_size(num_bytes: int) -> str:
    if not num_bytes:
        return "—"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class DetailPanel(QWidget):
    """Ficha completa de una pista, con portada."""

    def __init__(self) -> None:
        super().__init__()
        self.record: TrackRecord | None = None
        self.setMinimumWidth(260)
        self.setMaximumWidth(340)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self.cover = QLabel()
        self.cover.setFixedSize(_COVER_SIDE, _COVER_SIDE)
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setFrameShape(QFrame.StyledPanel)
        self.cover.setStyleSheet(f"color: {theme.MUTED}; border: 1px solid {theme.BORDER};")
        layout.addWidget(self.cover, 0, Qt.AlignHCenter)

        self.cover_state = QLabel("")
        self.cover_state.setAlignment(Qt.AlignCenter)
        self.cover_state.setWordWrap(True)
        layout.addWidget(self.cover_state)

        self.title = QLabel("—")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(self.title)

        self.subtitle = QLabel("")
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet(f"color: {theme.MUTED};")
        layout.addWidget(self.subtitle)

        self.grid = QGridLayout()
        self.grid.setColumnStretch(1, 1)
        self.grid.setVerticalSpacing(4)
        self.fields: dict[str, QLabel] = {}
        for row, name in enumerate(
            ("Álbum", "Año", "Duración", "Calidad", "Tamaño", "Archivo")
        ):
            etiqueta = QLabel(name)
            etiqueta.setStyleSheet(theme.LABEL_SECTION)
            valor = QLabel("—")
            valor.setWordWrap(True)
            valor.setStyleSheet("font-size: 12px;")
            valor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.grid.addWidget(etiqueta, row, 0, Qt.AlignTop)
            self.grid.addWidget(valor, row, 1, Qt.AlignTop)
            self.fields[name] = valor
        layout.addLayout(self.grid)

        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px;")
        layout.addWidget(self.notes)

        layout.addStretch(1)

        self.open_button = QPushButton("Abrir carpeta")
        self.open_button.clicked.connect(self._open_folder)
        self.open_button.setEnabled(False)
        layout.addWidget(self.open_button)

        self.clear()

    # --- contenido ---------------------------------------------------------

    def clear(self) -> None:
        self.record = None
        self.cover.setPixmap(QPixmap())
        self.cover.setText("sin portada")
        self.cover_state.setText("")
        self.title.setText("—")
        self.subtitle.setText("Selecciona una fila para ver su detalle.")
        for valor in self.fields.values():
            valor.setText("—")
        self.notes.setText("")
        self.open_button.setEnabled(False)

    def show_record(self, record: TrackRecord | None) -> None:
        if record is None:
            self.clear()
            return

        self.record = record
        self.title.setText(record.title or "—")
        self.subtitle.setText(record.artist or "artista sin determinar")

        self.fields["Álbum"].setText(record.album or "— falta —")
        self.fields["Año"].setText(str(record.year) if record.year else "— falta —")
        self.fields["Duración"].setText(_format_duration(record.duration))
        self.fields["Calidad"].setText(self._quality_text(record))
        self.fields["Tamaño"].setText(_format_size(record.size_bytes))
        self.fields["Archivo"].setText(record.file_name or "—")

        for nombre in ("Álbum", "Año"):
            falta = self.fields[nombre].text().startswith("—")
            self.fields[nombre].setStyleSheet(
                f"font-size: 12px; color: {theme.WARN};" if falta else "font-size: 12px;"
            )

        self.notes.setText("\n".join(f"· {n}" for n in record.notes))
        self._show_cover(record.cover_path)
        self.open_button.setEnabled(record.file_path is not None)

    def _quality_text(self, record: TrackRecord) -> str:
        """Salida frente a origen, que es lo que dice si la conversión sirvió."""
        if not record.bitrate:
            return "—"
        texto = f"{record.bitrate} kbps {record.codec or ''}".strip()
        if record.source_bitrate:
            texto += f"  (origen {record.source_bitrate})"
        return texto

    def _show_cover(self, path: Path | None) -> None:
        if path and Path(path).is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self.cover.setPixmap(
                    pixmap.scaled(_COVER_SIDE, _COVER_SIDE,
                                  Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                self.cover.setToolTip(str(path))
                self.cover_state.setText(f"portada · {Path(path).name}")
                self.cover_state.setStyleSheet(f"color: {theme.OK}; font-size: 11px;")
                return
        self.cover.setPixmap(QPixmap())
        self.cover.setText("sin portada")
        self.cover.setToolTip("")
        # Distinguir «no la busqué» de «la busqué y no había» evita que el
        # usuario se pregunte si la herramienta hizo algo.
        self.cover_state.setText("sin portada — pulsa «Buscar datos que faltan»")
        self.cover_state.setStyleSheet(f"color: {theme.WARN}; font-size: 11px;")

    def _open_folder(self) -> None:
        if self.record and self.record.file_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.record.file_path.parent)))
