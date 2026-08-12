"""La biblioteca: todo lo que está en Pulse, se tenga o no el archivo aquí.

Es la otra mitad de la mesa de trabajo. La bandeja enseña lo que falta por
subir —una lista que, cuando el trabajo va bien, está casi siempre vacía—, y sin
esta vista no había forma de mirar el catálogo desde aquí: había que abrir la
app de música para comprobar si algo entró, y con qué nombre.

Sale entera de `GET /v1/admin/tracks`, así que incluye **también lo que quedó en
espera**, que es justo lo que no se ve en ningún cliente y lo que más falta hace
revisar. El audio se escucha por `streamUrl`: no hace falta tenerlo en disco.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ui import theme
from ui.catalog_detail import CatalogDetail

TODAS = "Todas"
PUBLICADAS = "Publicadas"
EN_ESPERA = "En espera"
# «En espera» eran dos problemas distintos en el mismo montón, y desde la tabla
# no había forma de separarlos. A una le falta el año de un disco que existe y
# se arregla con «Poner año…»; a la otra le falta el disco entero, y fecharle el
# single inventado no la saca de ninguna parte. Verlos juntos llevaba a probar
# el botón equivocado quince veces.
FALTA_AÑO = "En espera · falta el año"
SIN_DISCO = "En espera · sin disco"


def _mmss(segundos: int) -> str:
    return f"{segundos // 60}:{segundos % 60:02d}" if segundos else "—"


class LibraryView(QWidget):
    """Tabla de solo lectura sobre el catálogo de Pulse."""

    play = Signal(str, str)   # streamUrl, etiqueta
    back = Signal()
    refresh = Signal()
    fix_year = Signal(object)   # la pista en espera que hay que rescatar
    set_album = Signal(object)  # (pista, álbum de destino)
    shelve = Signal()           # agrupar en «Inéditos» todas las sueltas

    def __init__(self) -> None:
        super().__init__()
        self._pistas: list = []
        self._albums: list[dict] = []

        # Mismos márgenes y espaciado que la mesa de revisión: son dos vistas de
        # la misma ventana y saltar entre ellas no debería parecer un cambio de
        # aplicación.
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        barra = QHBoxLayout()
        barra.setSpacing(8)

        # Sin esto la vista era un callejón sin salida: se entraba y no había
        # forma de volver a la tabla de trabajo.
        self.back_button = QPushButton("←  Volver")
        self.back_button.setToolTip("Volver a la tabla de trabajo.")
        self.back_button.clicked.connect(self.back.emit)
        barra.addWidget(self.back_button)

        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar por título, artista o álbum…")
        self.buscar.setClearButtonEnabled(True)
        self.buscar.textChanged.connect(self._pintar)
        barra.addWidget(self.buscar, 1)

        self.estado_box = QComboBox()
        self.estado_box.addItems([TODAS, PUBLICADAS, EN_ESPERA, FALTA_AÑO, SIN_DISCO])
        self.estado_box.setToolTip(
            "«Falta el año» se arregla aquí, con «Poner año…».\n"
            "«Sin disco» no: esas no tienen álbum al que ponerle nada.\n"
            "Se agrupan con:  python -m pulse_dl.rescatar --agrupar-sueltas"
        )
        self.estado_box.currentTextChanged.connect(self._pintar)
        barra.addWidget(self.estado_box)

        # Una pista en espera está subida pero fuera del catálogo, y el dato que
        # la retiene vive en el álbum: sin esto no había forma de rescatarla más
        # que volviendo a subir su MP3 entero.
        self.year_button = QPushButton("Poner año…")
        self.year_button.setToolTip(
            "Pone el año al disco de la pista seleccionada.\n"
            "Publica de golpe todas sus pistas que solo esperaban ese dato."
        )
        self.year_button.setEnabled(False)
        self.year_button.clicked.connect(self._pedir_año)
        barra.addWidget(self.year_button)

        # Una pista sin disco no tenía arreglo desde la ventana: «Poner año…»
        # no le sirve —no hay álbum al que ponérselo— y la única salida era la
        # línea de comandos. Esto le da el disco, que es lo que le falta.
        self.disco_button = QPushButton("Poner disco…")
        self.disco_button.setToolTip(
            "Mueve la pista a un disco que ya exista en Pulse.\n"
            "Si ese disco tiene año, la pista se publica al momento."
        )
        self.disco_button.setEnabled(False)
        self.disco_button.clicked.connect(self._pedir_disco)
        barra.addWidget(self.disco_button)

        # El arreglo de las sueltas, de una vez y sin elegir nada: no tienen
        # disco, así que el disco hay que creárselo. Pedirlo pista a pista era
        # hacer a mano lo que ya sabíamos hacer solo.
        self.shelf_button = QPushButton("Agrupar en «Inéditos»")
        self.shelf_button.setToolTip(
            "Reúne las pistas sin disco de cada artista en un álbum «Inéditos»\n"
            "con su foto, y las devuelve al catálogo. Enseña qué hará antes."
        )
        self.shelf_button.clicked.connect(self.shelve.emit)
        barra.addWidget(self.shelf_button)

        self.refresh_button = QPushButton("Actualizar")
        self.refresh_button.setToolTip("Vuelve a preguntar a Pulse qué tiene.")
        self.refresh_button.clicked.connect(self.refresh.emit)
        barra.addWidget(self.refresh_button)

        layout.addLayout(barra)

        self.tabla = QTableWidget(0, 5)
        self.tabla.setHorizontalHeaderLabels(["Título", "Artista", "Álbum", "Dur.", "Estado"])
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla.setAlternatingRowColors(True)
        cabecera = self.tabla.horizontalHeader()
        for columna, modo in enumerate((QHeaderView.Stretch, QHeaderView.Interactive,
                                        QHeaderView.Interactive, QHeaderView.ResizeToContents,
                                        QHeaderView.ResizeToContents)):
            cabecera.setSectionResizeMode(columna, modo)
        # Doble clic para escuchar: es el gesto que ya se espera de una lista de
        # canciones, y ahorra un botón por fila.
        self.tabla.doubleClicked.connect(self._escuchar)
        self.tabla.itemSelectionChanged.connect(self._on_seleccion)

        # Tabla y ficha, como en la mesa de revisión: la tabla responde a «qué
        # hay» y el panel a «qué es esto», que sobre una lista de cientos de
        # títulos es la mitad que faltaba. La carátula sale de la API, así que
        # se ve igual aunque el audio no esté en esta máquina.
        self.detalle = CatalogDetail()
        cuerpo = QHBoxLayout()
        cuerpo.setSpacing(12)
        cuerpo.addWidget(self.tabla, 1)
        cuerpo.addWidget(self.detalle)
        layout.addLayout(cuerpo, 1)

        pie = QHBoxLayout()
        self.estado = QLabel("")
        self.estado.setStyleSheet(f"color: {theme.MUTED};")
        pie.addWidget(self.estado, 1)

        # Ver un disco entero era imposible: había que teclear su título en el
        # buscador y acertar con el nombre exacto.
        self.album_button = QPushButton("Ver el disco")
        self.album_button.setToolTip("Filtra la lista por el álbum de la pista seleccionada.")
        self.album_button.setEnabled(False)
        self.album_button.clicked.connect(self._ver_disco)
        pie.addWidget(self.album_button)

        self.play_button = QPushButton("Escuchar")
        self.play_button.setToolTip("Reproduce la pista seleccionada desde Pulse.")
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(self._escuchar_seleccionada)
        pie.addWidget(self.play_button)

        self.clear_button = QPushButton("Quitar filtros")
        self.clear_button.setToolTip("Vuelve a enseñar el catálogo entero.")
        self.clear_button.clicked.connect(self._limpiar_filtros)
        pie.addWidget(self.clear_button)

        layout.addLayout(pie)

    def set_tracks(self, pistas: list, albums: list[dict] | None = None) -> None:
        self._pistas = list(pistas)
        # Los discos existentes son el destino posible de una pista suelta. Sin
        # ellos «Poner disco…» no tendría nada que ofrecer.
        self._albums = list(albums or [])
        self._pintar()

    def _visibles(self) -> list:
        texto = self.buscar.text().strip().lower()
        estado = self.estado_box.currentText()

        salida = []
        for pista in self._pistas:
            if estado == PUBLICADAS and not pista.is_published:
                continue
            if estado == EN_ESPERA and pista.is_published:
                continue
            if estado == FALTA_AÑO and (pista.is_published or pista.sin_disco):
                continue
            if estado == SIN_DISCO and (pista.is_published or not pista.sin_disco):
                continue
            if texto:
                campos = (pista.title, pista.artist, pista.album)
                if not any(texto in str(c).lower() for c in campos if c):
                    continue
            salida.append(pista)
        return salida

    def _pintar(self) -> None:
        pistas = self._visibles()
        self.tabla.setRowCount(len(pistas))

        for fila, pista in enumerate(pistas):
            publicada = pista.is_published
            # El estado dice además *por qué* espera. «En espera» a secas obliga
            # a abrir cada fila para averiguar cuál de los dos arreglos toca.
            estado = "publicada" if publicada else f"en espera · {pista.espera_por}"
            celdas = (
                pista.title or "",
                pista.artist or "",
                pista.album or "",
                _mmss(pista.duration),
                estado,
            )
            for columna, valor in enumerate(celdas):
                celda = QTableWidgetItem(valor)
                if columna == 4 and not publicada:
                    # Dos colores porque son dos problemas: el año se corrige
                    # desde aquí, el disco que falta no.
                    celda.setForeground(QColor(theme.FAIL if pista.sin_disco else theme.WARN))
                self.tabla.setItem(fila, columna, celda)

        total = len(self._pistas)
        sin_disco = sum(1 for p in self._pistas if not p.is_published and p.sin_disco)
        falta_año = sum(1 for p in self._pistas
                        if not p.is_published and not p.sin_disco)
        visible = f"{len(pistas)} de {total}" if len(pistas) != total else f"{total}"

        # El desglose va en el pie porque es la pregunta que se hace al mirar
        # esta pantalla: cuántas puedo arreglar yo ahora y cuántas no.
        partes = [f"{visible} pistas en Pulse"]
        if falta_año:
            partes.append(f"{falta_año} solo esperan el año")
        if sin_disco:
            partes.append(f"{sin_disco} sin disco")
        partes.append("doble clic para escuchar")
        self.estado.setText(" · ".join(partes))

        # Cuenta sobre el catálogo entero, no sobre lo que el filtro deje ver:
        # el agrupado tampoco se limita a lo visible.
        self.shelf_button.setEnabled(bool(sin_disco))
        self.shelf_button.setText(
            f"Agrupar en «Inéditos» ({sin_disco})" if sin_disco else "Agrupar en «Inéditos»"
        )

        # Repintar cambia las filas bajo los pies de la selección: sin esto, el
        # panel y los botones seguían describiendo una pista que el filtro ya no
        # enseña, y se podía pulsar un arreglo creyéndolo sobre otra cosa.
        self._on_seleccion()

    def _seleccionada(self):
        filas = {i.row() for i in self.tabla.selectedIndexes()}
        pistas = self._visibles()
        if len(filas) != 1:
            return None
        fila = filas.pop()
        return pistas[fila] if 0 <= fila < len(pistas) else None

    def _on_seleccion(self) -> None:
        pista = self._seleccionada()
        # Solo tiene sentido sobre lo que está esperando: a lo publicado no le
        # falta nada, y ofrecerlo invitaría a tocar lo que ya está bien.
        #
        # Y tampoco sobre una suelta: ahí el botón «funcionaría» —fecharía el
        # single inventado y la publicaría dentro de él—, que es peor que no
        # hacer nada, porque deja un disco basura en el catálogo con el nombre
        # de la canción. El panel de detalle explica cuál es su arreglo.
        arreglable = bool(pista and not pista.is_published and not pista.sin_disco)
        self.year_button.setEnabled(arreglable)
        # Mover de disco solo se ofrece sobre lo que está esperando. Reorganizar
        # el catálogo ya publicado es otra cosa, y no debe caer de un clic de más.
        self.disco_button.setEnabled(bool(pista and not pista.is_published and self._albums))
        self.year_button.setToolTip(
            "Esta pista no tiene disco al que ponerle el año.\n"
            "Su arreglo es agruparla:  python -m pulse_dl.rescatar --agrupar-sueltas"
            if pista is not None and not pista.is_published and pista.sin_disco else
            "Pone el año al disco de la pista seleccionada.\n"
            "Publica de golpe todas sus pistas que solo esperaban ese dato."
        )
        self.album_button.setEnabled(bool(pista and pista.album))
        self.play_button.setEnabled(bool(pista and pista.stream_url))
        self.detalle.show_track(pista)

    def _ver_disco(self) -> None:
        pista = self._seleccionada()
        if not pista or not pista.album:
            return
        # El filtro de estado se quita a la vez: pedir «este disco» y que falte
        # media cara porque el combo seguía en «En espera» es justo lo contrario
        # de lo que se pidió.
        self.estado_box.setCurrentText(TODAS)
        self.buscar.setText(pista.album)

    def _limpiar_filtros(self) -> None:
        self.buscar.clear()
        self.estado_box.setCurrentText(TODAS)

    def _escuchar_seleccionada(self) -> None:
        pista = self._seleccionada()
        if pista and pista.stream_url:
            self.play.emit(pista.stream_url, f"{pista.artist or '?'} — {pista.title}")

    def _discos_para(self, pista) -> list[tuple[str, dict]]:
        """Los discos que se le pueden ofrecer, los suyos primero.

        «Suyos» se decide por inclusión, no por igualdad: el mismo artista puede
        estar partido en dos fichas —«Bob Marley» y «Bob Marley and the
        Wailers»— y exigir coincidencia exacta escondería justo el disco al que
        pertenece la pista, que es el que se está buscando.
        """
        suyo = (pista.artist or "").strip().lower()

        def es_del_artista(album: dict) -> bool:
            otro = (album.get("artistName") or "").strip().lower()
            return bool(suyo and otro) and (suyo in otro or otro in suyo)

        def etiqueta(album: dict, propio: bool) -> str:
            año = album.get("year") or 0
            fecha = str(año) if año else "sin año"
            titulo = album.get("title") or "—"
            return f"{titulo} · {fecha}" if propio else \
                f"{album.get('artistName') or '—'} — {titulo} · {fecha}"

        propios = sorted((a for a in self._albums if es_del_artista(a)),
                         key=lambda a: (a.get("title") or "").lower())
        resto = sorted((a for a in self._albums if not es_del_artista(a)),
                       key=lambda a: ((a.get("artistName") or "").lower(),
                                      (a.get("title") or "").lower()))
        return ([(etiqueta(a, True), a) for a in propios]
                + [(etiqueta(a, False), a) for a in resto])

    def _pedir_disco(self) -> None:
        pista = self._seleccionada()
        if not pista:
            return
        opciones = self._discos_para(pista)
        if not opciones:
            QMessageBox.information(self, "Sin discos",
                                    "No hay ningún álbum en Pulse al que mover la pista.")
            return

        etiquetas = [e for e, _ in opciones]
        elegida, aceptado = QInputDialog.getItem(
            self, "Poner disco",
            f"¿A qué disco pertenece «{pista.title}»?", etiquetas, 0, False,
        )
        if not aceptado:
            return

        album = dict(opciones[etiquetas.index(elegida)][1])
        if not album.get("year"):
            # Mover a un disco sin fechar la deja igual de fuera del catálogo:
            # decirlo antes evita el viaje y la sorpresa de verla seguir en espera.
            seguir = QMessageBox.question(
                self, "Ese disco tampoco tiene año",
                f"«{album.get('title')}» está sin fechar, así que la pista se "
                "moverá pero seguirá en espera.\n\nDespués tendrás que ponerle "
                "el año al disco. ¿Moverla igualmente?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if seguir != QMessageBox.Yes:
                return

        self.set_album.emit((pista, album))

    def _pedir_año(self) -> None:
        pista = self._seleccionada()
        if not pista:
            return
        año, aceptado = QInputDialog.getInt(
            self, "Poner año al disco",
            f"Año de «{pista.album or pista.title}»:",
            value=2020, minValue=1900, maxValue=2100,
        )
        if aceptado:
            self.fix_year.emit((pista, año))

    def _escuchar(self, index) -> None:
        pistas = self._visibles()
        if not 0 <= index.row() < len(pistas):
            return
        pista = pistas[index.row()]
        if pista.stream_url:
            self.play.emit(pista.stream_url, f"{pista.artist or '?'} — {pista.title}")
