"""Panel lateral de la biblioteca: la carátula y la ficha de lo publicado.

Es el equivalente de `detail.py` para el otro lado de la ventana. La diferencia
no es cosmética: aquella pista está en disco y esta no necesariamente, así que
la portada no se lee de un archivo sino que **la sirve la API**.

Eso obliga a bajarla por red, y bajarla por red no puede pasar en el hilo de la
ventana: recorrer una lista de cientos de pistas con la flecha del teclado
lanzaría una petición por cada una y la interfaz se congelaría en cada salto.
Se resuelve con dos cosas:

  · un hilo del pool por descarga, para no bloquear nunca la interfaz;
  · una caché por URL, porque las pistas de un disco comparten carátula y la
    segunda en adelante debe salir instantánea.

Cuando la respuesta llega tarde y la selección ya cambió, se descarta: pintar
la portada del disco anterior sobre la ficha del actual es peor que no pintar
nada.
"""

from __future__ import annotations

import urllib.error
import urllib.request

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)

from ui import theme

_COVER_SIDE = 190
_TIMEOUT = 15


def _mmss(segundos: int) -> str:
    return f"{segundos // 60}:{segundos % 60:02d}" if segundos else "—"


class _FetchSignals(QObject):
    done = Signal(str, bytes)


class _Fetch(QRunnable):
    """Baja una carátula. Un fallo devuelve vacío: no hay nada que reintentar.

    El emisor de señales llega de fuera y no se crea aquí a propósito. El pool
    se adueña del runnable y lo destruye en cuanto `run` termina; si el QObject
    de las señales colgara de él, moriría con él y la emisión reventaría con
    «Signal source has been deleted». Viviendo en el panel dura lo que dura la
    ventana.
    """

    def __init__(self, url: str, signals: _FetchSignals) -> None:
        super().__init__()
        self.url = url
        self._signals = signals

    def run(self) -> None:
        try:
            with urllib.request.urlopen(self.url, timeout=_TIMEOUT) as respuesta:
                datos = respuesta.read()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            datos = b""
        try:
            self._signals.done.emit(self.url, datos)
        except RuntimeError:
            # La ventana se cerró mientras la carátula venía de camino. No hay a
            # quién avisar, y no es un fallo: es el final normal de una descarga
            # que ya no le importa a nadie.
            pass


class CatalogDetail(QWidget):
    """Ficha de una pista del catálogo, con su carátula."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumWidth(240)
        self.setMaximumWidth(320)

        self._pool = QThreadPool.globalInstance()
        self._cache: dict[str, QPixmap] = {}
        self._esperando: str | None = None
        # Uno solo para todas las descargas, y del panel: ver `_Fetch`.
        self._signals = _FetchSignals()
        self._signals.done.connect(self._llego)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self.cover = QLabel()
        self.cover.setFixedSize(_COVER_SIDE, _COVER_SIDE)
        self.cover.setAlignment(Qt.AlignCenter)
        self.cover.setFrameShape(QFrame.StyledPanel)
        self.cover.setStyleSheet(f"color: {theme.MUTED}; border: 1px solid {theme.BORDER};")
        layout.addWidget(self.cover, 0, Qt.AlignHCenter)

        self.title = QLabel("—")
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(self.title)

        self.subtitle = QLabel("")
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet(f"color: {theme.MUTED};")
        layout.addWidget(self.subtitle)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        self.fields: dict[str, QLabel] = {}
        for fila, nombre in enumerate(("Álbum", "Año", "Duración", "Estado")):
            etiqueta = QLabel(nombre)
            etiqueta.setStyleSheet(theme.LABEL_SECTION)
            valor = QLabel("—")
            valor.setWordWrap(True)
            valor.setStyleSheet("font-size: 12px;")
            valor.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            grid.addWidget(etiqueta, fila, 0, Qt.AlignTop)
            grid.addWidget(valor, fila, 1, Qt.AlignTop)
            self.fields[nombre] = valor
        layout.addLayout(grid)

        self.aviso = QLabel("")
        self.aviso.setWordWrap(True)
        self.aviso.setStyleSheet(f"color: {theme.WARN}; font-size: 11px;")
        layout.addWidget(self.aviso)

        layout.addStretch(1)
        self.clear()

    def clear(self) -> None:
        self._esperando = None
        self.cover.setPixmap(QPixmap())
        self.cover.setText("sin selección")
        self.title.setText("—")
        self.subtitle.setText("Selecciona una pista para ver su disco.")
        for valor in self.fields.values():
            valor.setText("—")
        self.aviso.setText("")

    def show_track(self, pista) -> None:
        if pista is None:
            self.clear()
            return

        self.title.setText(pista.title or "—")
        self.subtitle.setText(pista.artist or "—")
        self.fields["Álbum"].setText(pista.album or "— sin disco —")
        self.fields["Año"].setText(str(pista.year) if pista.year else "— falta —")
        self.fields["Duración"].setText(_mmss(pista.duration))
        self.fields["Estado"].setText(
            "publicada" if pista.is_published else f"en espera · {pista.espera_por}"
        )

        for nombre in ("Álbum", "Año"):
            falta = self.fields[nombre].text().startswith("—")
            self.fields[nombre].setStyleSheet(
                f"font-size: 12px; color: {theme.WARN};" if falta else "font-size: 12px;"
            )
        self.fields["Estado"].setStyleSheet(
            "font-size: 12px;" if pista.is_published else f"font-size: 12px; color: {theme.WARN};"
        )

        # Dos motivos, dos arreglos. El aviso decía siempre el del año, así que
        # sobre una pista sin disco mandaba a pulsar un botón que no la iba a
        # sacar de la espera: le pondría fecha a un single inventado y la
        # publicaría dentro de él.
        if pista.is_published:
            aviso = ""
        elif pista.sin_disco:
            aviso = ("Está subida pero no pertenece a ningún disco: la API le fabricó "
                     "un single con su propio nombre. «Poner año…» no la arregla.\n"
                     "Se agrupan todas las de este artista con:\n"
                     "    python -m pulse_dl.rescatar --agrupar-sueltas")
        else:
            aviso = (f"Está subida pero fuera del catálogo: le falta el año de "
                     f"«{pista.album}». Pulsa «Poner año…» para publicarla, y "
                     "saldrán a la vez todas las pistas de ese disco.")
        self.aviso.setText(aviso)
        self._pintar_portada(pista.cover_url)

    # --- portada -----------------------------------------------------------

    def _pintar_portada(self, url: str | None) -> None:
        self._esperando = url

        if not url:
            self._sin_portada("sin carátula")
            return

        cacheada = self._cache.get(url)
        if cacheada is not None:
            self._poner(cacheada) if not cacheada.isNull() else self._sin_portada("sin carátula")
            return

        self.cover.setPixmap(QPixmap())
        self.cover.setText("cargando…")
        self._pool.start(_Fetch(url, self._signals))

    def _llego(self, url: str, datos: bytes) -> None:
        pixmap = QPixmap()
        if datos:
            pixmap.loadFromData(datos)
        # Se cachea incluso el fallo: si la URL no dio imagen, volver a pedirla
        # al pasar por la fila otra vez daría el mismo nada, más la espera.
        self._cache[url] = pixmap

        # La selección pudo cambiar mientras bajaba. Pintar ahora sería poner la
        # carátula de un disco sobre la ficha de otro.
        if self._esperando != url:
            return
        self._poner(pixmap) if not pixmap.isNull() else self._sin_portada("sin carátula")

    def _poner(self, pixmap: QPixmap) -> None:
        self.cover.setPixmap(
            pixmap.scaled(_COVER_SIDE, _COVER_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def _sin_portada(self, texto: str) -> None:
        self.cover.setPixmap(QPixmap())
        self.cover.setText(texto)
