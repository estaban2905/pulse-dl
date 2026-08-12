"""Escuchar una pista sin salir de la mesa de trabajo.

Existe por una razón concreta: revisar metadata a ciegas es adivinar. Un archivo
llamado «Artista - Título» puede ser otra canción, una versión en directo o
treinta segundos de silencio, y eso no se ve en ninguna columna. Darle a play es
la única comprobación que de verdad responde «¿es esto lo que dice ser?».

Sirve las dos procedencias con el mismo control, porque para quien escucha son
lo mismo:

  · un archivo de `audio/`, lo que aún no se ha subido;
  · el `streamUrl` de la API, para lo que ya está publicado y puede que ni
    siquiera esté en el disco.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

from ui import theme


def _mmss(ms: int) -> str:
    segundos = max(0, ms // 1000)
    return f"{segundos // 60}:{segundos % 60:02d}"


class PlayerBar(QWidget):
    """Barra de reproducción: play/pausa, posición y volumen.

    Se oculta hasta que hay algo que sonar, para no ocupar sitio con controles
    de nada.
    """

    def __init__(self) -> None:
        super().__init__()
        self._output = QAudioOutput()
        self._output.setVolume(0.8)
        self._player = QMediaPlayer()
        self._player.setAudioOutput(self._output)
        self._fuente: str | None = None
        self._arrastrando = False

        fila = QHBoxLayout(self)
        fila.setContentsMargins(0, 4, 0, 0)
        fila.setSpacing(8)

        self.play_button = QPushButton("▶")
        self.play_button.setFixedWidth(36)
        self.play_button.setToolTip("Escuchar (Espacio)")
        self.play_button.clicked.connect(self.toggle)
        fila.addWidget(self.play_button)

        self.titulo = QLabel("")
        self.titulo.setStyleSheet(f"color: {theme.MUTED};")
        self.titulo.setMinimumWidth(120)
        fila.addWidget(self.titulo, 1)

        self.reloj = QLabel("0:00 / 0:00")
        self.reloj.setStyleSheet(f"color: {theme.MUTED};")
        fila.addWidget(self.reloj)

        self.barra = QSlider(Qt.Horizontal)
        self.barra.setRange(0, 0)
        # Mientras el usuario arrastra, la posición la manda él: dejar que el
        # reproductor siga moviendo el pulgar lo haría saltar bajo el dedo.
        self.barra.sliderPressed.connect(lambda: setattr(self, "_arrastrando", True))
        self.barra.sliderReleased.connect(self._soltar)
        self.barra.setMinimumWidth(160)
        fila.addWidget(self.barra, 2)

        volumen = QSlider(Qt.Horizontal)
        volumen.setRange(0, 100)
        volumen.setValue(80)
        volumen.setFixedWidth(80)
        volumen.setToolTip("Volumen")
        volumen.valueChanged.connect(lambda v: self._output.setVolume(v / 100))
        fila.addWidget(volumen)

        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.errorOccurred.connect(self._on_error)

        self.setVisible(False)

    # --- API ----------------------------------------------------------------

    def load(self, fuente: str | Path | None, etiqueta: str = "") -> None:
        """Prepara una pista. La misma dos veces no reinicia lo que ya suena."""
        if not fuente:
            self.stop()
            self.setVisible(False)
            return

        clave = str(fuente)
        self.setVisible(True)
        self.titulo.setText(etiqueta)

        if clave == self._fuente:
            return

        self._fuente = clave
        url = (
            QUrl(clave) if clave.startswith(("http://", "https://"))
            else QUrl.fromLocalFile(str(Path(clave).resolve()))
        )
        self._player.setSource(url)

    def toggle(self) -> None:
        if not self._fuente:
            return
        if self._player.playbackState() == QMediaPlayer.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def stop(self) -> None:
        self._player.stop()
        self._fuente = None

    # --- reacciones del reproductor -----------------------------------------

    def _soltar(self) -> None:
        self._arrastrando = False
        self._player.setPosition(self.barra.value())

    def _on_position(self, ms: int) -> None:
        if not self._arrastrando:
            self.barra.setValue(ms)
        self.reloj.setText(f"{_mmss(ms)} / {_mmss(self._player.duration())}")

    def _on_duration(self, ms: int) -> None:
        self.barra.setRange(0, ms)
        self.reloj.setText(f"{_mmss(self._player.position())} / {_mmss(ms)}")

    def _on_state(self, estado) -> None:
        sonando = estado == QMediaPlayer.PlayingState
        self.play_button.setText("⏸" if sonando else "▶")

    def _on_error(self, *_args) -> None:
        # Un archivo que no suena es información útil sobre el archivo, no un
        # fallo de la ventana: se dice y se sigue.
        self.titulo.setText(f"no se pudo reproducir — {self._player.errorString()}")
