"""Mesa de trabajo: pegar URLs, descargar, revisar metadata y publicar.

La ventana no sabe descargar. Lanza el motor en un hilo aparte y se limita a
reflejar los eventos que este emite, que es la misma corriente que consume el
CLI con --json.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QFrame, QScrollArea, QSplitter, QStackedWidget, QStatusBar, QTableView,
    QVBoxLayout, QWidget,
)

from pulse_dl.config import BROWSERS, QUALITY_PRESETS, AudioFormat, OnDuplicate, Settings
from pulse_dl.catalog import Catalog, CatalogUnavailable
from pulse_dl.enrich import enrich, needs_lookup
from pulse_dl.events import Event, Stage
from pulse_dl.models import QueueItem
from pulse_dl.pipeline import Batch
from pulse_dl.tools import missing_tools
from pulse_dl.urls import is_playlist, parse_urls
from pulse_dl import discard, inbox, publish, readiness, recover, rescatar
from ui import filters, theme
from ui.detail import DetailPanel
from ui.library_view import LibraryView
from ui.player import PlayerBar
from ui.summary import SummaryBar
from ui.table import COL_TITLE, COLUMNS, QueueModel, StateDelegate


# A qué pantalla ir cuando vuelva la consulta a la API. La misma respuesta
# alimenta la bandeja y la biblioteca, así que lo único que cambia es el destino.
INBOX = "bandeja"
LIBRARY = "biblioteca"


class LookupWorker(QObject):
    """Consulta MusicBrainz fuera del hilo de la interfaz.

    Va en su propio hilo porque el límite de una petición por segundo
    congelaría la ventana durante toda la tanda.
    """

    progress = Signal(int, str)
    finished = Signal(object)

    def __init__(self, records, covers_dir: Path, catalog=None) -> None:
        super().__init__()
        self.records = records
        self.covers_dir = covers_dir
        self.catalog = catalog

    def run(self) -> None:
        def report(index, record, state):
            self.progress.emit(index, f"{record.title} — {state}")

        try:
            result = enrich(self.records, covers_dir=self.covers_dir,
                            catalog=self.catalog, on_progress=report)
        except Exception as error:  # noqa: BLE001
            self.progress.emit(0, f"fallo al consultar: {error}")
            result = None
        self.finished.emit(result)


class InboxWorker(QObject):
    """Arma la bandeja fuera del hilo de la interfaz.

    Va aparte por dos costes que no se ven al leer el código: la consulta a la
    API tarda lo que tarde la red, y medir el audio lanza un ffprobe por
    archivo. Hacerlo en el hilo de la ventana la dejaba «no responde».

    `with_inbox` separa las dos preguntas que antes viajaban siempre juntas.
    Enseñar la biblioteca solo necesita el catálogo —una petición—; saber qué
    falta por subir obliga además a medir la carpeta entera. Pedir lo segundo
    para pintar lo primero costaba un ffprobe por archivo en cada clic.
    """

    # registros llega como None cuando no se pidió la bandeja, que es distinto
    # de la lista vacía: esa significa que no falta nada por subir.
    finished = Signal(object, object, str)   # catálogo, registros, error

    def __init__(self, settings: Settings, *, with_inbox: bool = True) -> None:
        super().__init__()
        self.settings = settings
        self.with_inbox = with_inbox

    def run(self) -> None:
        try:
            token = publish.token_from_env()
            catalogo = Catalog.from_admin_payload(
                Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
            )
            registros = None
            if self.with_inbox:
                borradores = inbox.Drafts(self.settings.drafts_path)
                registros = inbox.scan(self.settings, catalogo, drafts=borradores)
        except (CatalogUnavailable, publish.MissingToken) as error:
            self.finished.emit(None, None, str(error))
            return
        except Exception as error:  # noqa: BLE001 - nunca debe matar la ventana
            self.finished.emit(None, None, f"{type(error).__name__}: {error}")
            return
        self.finished.emit(catalogo, registros, "")


class PublishWorker(QObject):
    """Sube las pistas a la API fuera del hilo de la interfaz.

    Cada pista viaja con su MP3 entero, así que una tanda son megabytes y
    minutos: hacerlo en el hilo de la ventana la dejaría congelada.
    """

    progress = Signal(int, int, str)
    finished = Signal(object, str)   # informe, error

    def __init__(self, records, settings: Settings, catalog, only_new: bool) -> None:
        super().__init__()
        self.records = records
        self.settings = settings
        self.catalog = catalog
        self.only_new = only_new

    def run(self) -> None:
        try:
            token = publish.token_from_env()
            # La verdad se pregunta ahora, no cuando se abrió la ventana. Entre
            # una cosa y otra pueden haberse subido pistas, y publicar con la
            # foto vieja es lo que reenviaba lo que ya estaba en la API. Este
            # hilo no es el de la interfaz, así que la consulta no la congela.
            catalogo = Catalog.from_admin_payload(
                Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
            )
            informe = publish.publish(
                self.records, self.settings, token=token, catalog=catalogo,
                only_new=self.only_new, on_progress=self.progress.emit,
            )
        except (publish.MissingToken, CatalogUnavailable) as error:
            self.finished.emit(None, str(error))
            return
        except Exception as error:  # noqa: BLE001 - nunca debe matar la ventana
            self.finished.emit(None, f"{type(error).__name__}: {error}")
            return
        self.finished.emit(informe, "")


class ShelfWorker(QObject):
    """Agrupa en «Inéditos» las pistas que no pertenecen a ningún disco.

    Va en dos viajes a propósito: primero planea y no escribe nada, para poder
    enseñar qué va a pasar, y solo después aplica lo que el usuario aprobó. Esto
    cambia datos ya publicados, así que enseñarlo antes no es un lujo.

    El catálogo se relee al planear en vez de usar el que tenga la ventana: entre
    abrirla y pulsar el botón pueden haberse arreglado pistas, y agrupar sobre
    una foto vieja movería lo que ya estaba en su sitio.
    """

    finished = Signal(object, object, str)   # grupos, informe, error

    def __init__(self, grupos: list | None = None) -> None:
        super().__init__()
        self.grupos = grupos

    def run(self) -> None:
        try:
            token = publish.token_from_env()
            if self.grupos is None:
                payload = Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
                # También las publicadas: las que se subieron antes de que
                # existiera el estante entraron al catálogo dentro de un álbum
                # falso de una sola canción. Nada las señala —están publicadas,
                # así que no salen en «en espera»— pero siguen igual de sueltas,
                # y son justamente las que hay que recoger.
                grupos, _ = rescatar.ineditos(
                    payload, rescatar.sueltas(payload, incluir_publicadas=True)
                )
                self.finished.emit(grupos, None, "")
                return
            self.finished.emit(self.grupos, rescatar.apply(self.grupos, token=token), "")
        except (publish.MissingToken, CatalogUnavailable, RuntimeError) as error:
            self.finished.emit(None, None, str(error))
        except Exception as error:  # noqa: BLE001 - nunca debe matar la ventana
            self.finished.emit(None, None, f"{type(error).__name__}: {error}")


class Worker(QObject):
    """Ejecuta el lote fuera del hilo de la interfaz."""

    event = Signal(object)
    finished = Signal(object)

    def __init__(self, settings: Settings, urls: list[str], catalog=None) -> None:
        super().__init__()
        self.settings = settings
        self.urls = urls
        self.batch = Batch(settings, self.event.emit, catalog)

    def run(self) -> None:
        try:
            result = self.batch.run(self.urls)
        except Exception as error:  # noqa: BLE001 - un fallo aquí no debe matar la app
            self.event.emit(Event(kind="fatal", message=f"{type(error).__name__}: {error}"))
            result = None
        self.finished.emit(result)

    def cancel(self) -> None:
        self.batch.cancel()


class PasteView(QWidget):
    """Primera pantalla: URLs y ajustes del lote."""

    start = Signal()

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        layout.addWidget(QLabel("Pega las URLs, una por línea:"))
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://…\nhttps://…")
        self.urls.textChanged.connect(self._update_counter)
        layout.addWidget(self.urls, 1)

        self.counter = QLabel("0 válidas")
        self.counter.setStyleSheet(f"color: {theme.MUTED};")
        layout.addWidget(self.counter)

        options = QHBoxLayout()
        options.setSpacing(8)

        self.format_box = QComboBox()
        for value in AudioFormat:
            self.format_box.addItem(value.value, value)
        options.addWidget(QLabel("Formato:"))
        options.addWidget(self.format_box)

        self.quality_box = QComboBox()
        for preset in QUALITY_PRESETS:
            self.quality_box.addItem(preset)
        self.quality_box.setCurrentText("v2")
        options.addWidget(QLabel("Calidad:"))
        options.addWidget(self.quality_box)

        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 4)
        self.concurrency.setValue(1)
        options.addWidget(QLabel("Simultáneas:"))
        options.addWidget(self.concurrency)

        self.cookies_box = QComboBox()
        self.cookies_box.addItem("sin cookies", None)
        for navegador in BROWSERS:
            self.cookies_box.addItem(navegador, navegador)
        self.cookies_box.setToolTip(
            "YouTube pide verificar que no eres un bot en muchas descargas.\n"
            "Elige el navegador donde tengas la sesión iniciada.\n"
            "Firefox suele funcionar mejor en Windows: Chrome y Edge cifran\n"
            "sus cookies y a veces no se pueden leer."
        )
        options.addWidget(QLabel("Cookies de:"))
        options.addWidget(self.cookies_box)

        options.addStretch(1)
        layout.addLayout(options)

        folder_row = QHBoxLayout()
        self.folder = Path.cwd() / "salida"
        self.folder_label = QLabel(str(self.folder))
        self.folder_label.setStyleSheet(f"color: {theme.INK_SOFT};")
        browse = QPushButton("Carpeta…")
        browse.clicked.connect(self._choose_folder)
        self.library_button = QPushButton("Ver qué falta subir")
        self.library_button.setToolTip(
            "Pregunta a Pulse qué tiene y lo compara con la carpeta.\n"
            "Trae a la tabla solo las pistas que aún no están subidas:\n"
            "lo que ya está publicado no aparece, porque no hay nada que hacer con ello."
        )
        # La biblioteca no puede colgar de tener trabajo pendiente. Cuando no
        # falta nada por subir —que es como debe estar esto la mayor parte del
        # tiempo— la única pantalla accesible era esta, y el catálogo quedaba
        # inalcanzable justo cuando ya no hay otra cosa que mirar.
        self.catalog_button = QPushButton("Biblioteca")
        self.catalog_button.setToolTip(
            "Abre el catálogo de Pulse: todo lo publicado y lo que quedó en espera.\n"
            "No hace falta tener nada pendiente para consultarlo."
        )
        folder_row.addWidget(browse)
        folder_row.addWidget(self.library_button)
        folder_row.addWidget(self.catalog_button)
        folder_row.addWidget(self.folder_label, 1)
        layout.addLayout(folder_row)

        self.start_button = QPushButton("Iniciar descargas")
        self.start_button.setMinimumHeight(36)
        self.start_button.clicked.connect(self.start.emit)
        layout.addWidget(self.start_button)

    def _update_counter(self) -> None:
        url_list = parse_urls(self.urls.toPlainText())

        # Decir que una lista se va a expandir antes de pulsar, no después: de
        # otro modo pegas un enlace, ves «1 válida» y no sabes si va a bajar una
        # canción o el disco entero.
        listas = sum(1 for u in url_list.valid if is_playlist(u))
        resumen = url_list.summary
        if listas:
            cual = "lista" if listas == 1 else "listas"
            resumen += f" · {listas} {cual} — se expandirá(n) al iniciar"

        self.counter.setText(resumen)
        self.counter.setStyleSheet(
            f"color: {theme.WARN};" if url_list.truncated else f"color: {theme.MUTED};"
        )
        self.counter.setToolTip(
            "Cortadas:\n" + "\n".join(url_list.truncated) if url_list.truncated else ""
        )

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Carpeta de destino", str(self.folder))
        if chosen:
            self.folder = Path(chosen)
            self.folder_label.setText(chosen)


    def settings(self) -> Settings:
        return Settings(
            out_dir=self.folder,
            # currentText, no currentData: Qt devuelve los str-Enum como cadena.
            audio_format=AudioFormat(self.format_box.currentText()),
            quality=self.quality_box.currentText(),
            concurrency=self.concurrency.value(),
            on_duplicate=OnDuplicate.SKIP,
            # currentText en lugar de currentData, que Qt degrada a cadena.
            cookies_from_browser=(
                self.cookies_box.currentText()
                if self.cookies_box.currentIndex() > 0 else None
            ),
        )


class ReviewView(QWidget):
    """Segunda pantalla: la tabla donde se corrige antes de exportar."""

    back = Signal()
    library = Signal()
    send = Signal()
    discard = Signal()

    def __init__(self, model: QueueModel) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Lo primero que se ve: en qué estado está la tanda.
        self.summary = SummaryBar()
        layout.addWidget(self.summary)

        # Pestañas y buscador: una tanda larga mezcla lo que baja, lo que ya
        # está y lo que reventó, y cada cosa se mira en un momento distinto.
        pestañas = QHBoxLayout()
        pestañas.setSpacing(6)
        self.tab_buttons: dict[str, QPushButton] = {}
        for clave, etiqueta in ((filters.TODAS, "Todas"),
                                (filters.DESCARGANDO, "Descargando"),
                                (filters.DESCARGADAS, "Descargadas"),
                                (filters.PROBLEMAS, "Con problemas")):
            boton = QPushButton(etiqueta)
            boton.setCheckable(True)
            boton.setChecked(clave == filters.TODAS)
            boton.clicked.connect(lambda _=False, c=clave: self._set_grupo(c))
            self.tab_buttons[clave] = boton
            pestañas.addWidget(boton)

        self.biblioteca_button = QPushButton("Biblioteca")
        self.biblioteca_button.setToolTip(
            "Todo lo que está en Pulse, se tenga o no el archivo aquí.\n"
            "Incluye lo que quedó en espera, que no se ve en la app de música."
        )
        self.biblioteca_button.clicked.connect(self.library.emit)
        pestañas.addWidget(self.biblioteca_button)

        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Filtrar por título, artista o álbum…")
        self.buscar.setClearButtonEnabled(True)
        self.buscar.textChanged.connect(self._on_buscar)
        pestañas.addWidget(self.buscar, 1)
        layout.addLayout(pestañas)

        self._model = model
        self.proxy = filters.QueueFilter(self)
        self.proxy.setSourceModel(model)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setItemDelegateForColumn(1, StateDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
            | QAbstractItemView.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        for column, (_, width, _) in enumerate(COLUMNS):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(COL_TITLE, QHeaderView.Stretch)

        # La tabla resume; el panel muestra el detalle de la fila elegida.
        #
        # Va dentro de un área con desplazamiento porque su contenido —portada
        # de 190 px, seis campos y las notas— imponía una altura mínima mayor
        # que la pantalla en portátiles, y Qt no podía colocar la ventana.
        self.detail = DetailPanel()
        detail_scroll = QScrollArea()
        detail_scroll.setWidget(self.detail)
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.NoFrame)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail_scroll.setMinimumWidth(240)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.table)
        split.addWidget(detail_scroll)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)

        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        model.dataChanged.connect(self._refresh_detail)

        # El reproductor no vive aquí: lo pone la ventana debajo del stack. Si
        # colgara de esta pantalla, escuchar algo desde la Biblioteca dejaría
        # los controles en otra vista y no habría ni forma de pausar.
        self.player: PlayerBar | None = None

        # Registro: sin él, un fallo del motor se queda en una palabra roja y el
        # usuario no tiene forma de saber qué ocurrió.
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setFixedHeight(130)
        self.log.setStyleSheet(
            f"font-family: {theme.MONO}; font-size: 11px; color: {theme.INK_SOFT};"
        )
        self.log.setVisible(False)
        layout.addWidget(self.log)

        # Pie en dos grupos: a la izquierda lo que prepara los datos, a la
        # derecha lo que cierra el trabajo. Antes estaba todo en fila y no se
        # distinguía «buscar portadas» de «exportar».
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.back_button = QPushButton("←  URLs")
        self.back_button.setToolTip("Volver a la pantalla de pegar URLs.")
        self.back_button.clicked.connect(self.back.emit)
        footer.addWidget(self.back_button)

        self.lookup_button = QPushButton("Completar datos")
        self.lookup_button.setToolTip(
            "Consulta MusicBrainz para rellenar álbum, año y portada.\n"
            "Va a una petición por segundo, así que tarda."
        )
        footer.addWidget(self.lookup_button)

        # Descartar no lleva botón: es la tecla de siempre. El atajo cuelga de la
        # vista entera, no de la tabla, para que funcione aunque el foco esté en
        # el panel de detalle.
        borrar = QShortcut(QKeySequence.Delete, self)
        borrar.activated.connect(self.discard.emit)

        self.status = QLabel("")
        self.status.setStyleSheet(f"color: {theme.MUTED};")
        footer.addWidget(self.status, 1)

        self.cancel_button = QPushButton("Detener")
        footer.addWidget(self.cancel_button)

        self.send_button = QPushButton("Publicar")
        self.send_button.setObjectName("primary")
        self.send_button.setMinimumHeight(34)
        self.send_button.setToolTip(
            "Sube a la API las pistas que aún no están publicadas:\n"
            "el audio, la portada y los datos, en una sola petición.\n\n"
            "No hace falta que los dos proyectos estén en la misma máquina."
        )
        self.send_button.clicked.connect(self.send.emit)
        footer.addWidget(self.send_button)

        layout.addLayout(footer)

    def busy(self, activo: bool) -> None:
        """Bloquea lo que no debe pulsarse dos veces mientras algo corre."""
        for boton in (self.lookup_button, self.send_button):
            boton.setEnabled(not activo)

    def _on_selection(self, *_) -> None:
        self._refresh_detail()

    def _refresh_detail(self, *_) -> None:
        filas = self.table.selectionModel().selectedRows()
        if not filas:
            self.detail.clear()
            if self.player:
                self.player.load(None)
            return
        items = self._model.items
        # La fila de la tabla es la del proxy: con un filtro puesto no coincide
        # con la del modelo, y usarla directamente enseñaba el detalle de otra.
        fila = self.proxy.mapToSource(filas[0]).row()
        record = items[fila].record if 0 <= fila < len(items) else None
        self.detail.show_record(record)

        # La barra la coloca la ventana, así que puede no existir todavía si la
        # selección cambia mientras se construye la pantalla.
        if not self.player:
            return
        if record and record.file_path and Path(record.file_path).is_file():
            self.player.load(record.file_path, f"{record.artist or '?'} — {record.title}")
        else:
            self.player.load(None)

    def selected_records(self) -> list:
        """Las fichas de las filas resaltadas en la tabla.

        Es la selección de siempre —clic, Ctrl+clic, Mayús+clic—, distinta de
        las casillas: la casilla dice «esta se exporta», el resaltado dice
        «sobre esta quiero actuar ahora».
        """
        items = self._model.items
        filas = sorted({self.proxy.mapToSource(i).row()
                        for i in self.table.selectionModel().selectedRows()})
        return [items[f].record for f in filas if 0 <= f < len(items) and items[f].record]

    def select_row(self, row: int) -> None:
        """Deja seleccionada una fila del modelo, si el filtro la deja ver."""
        indice = self.proxy.mapFromSource(self._model.index(row, 0))
        if indice.isValid():
            self.table.selectRow(indice.row())

    def _set_grupo(self, grupo: str) -> None:
        for clave, boton in self.tab_buttons.items():
            boton.setChecked(clave == grupo)
        self.proxy.set_grupo(grupo)
        self.refresh_tabs()

    def _on_buscar(self, texto: str) -> None:
        self.proxy.set_texto(texto)

    def refresh_tabs(self) -> None:
        """Cada pestaña dice cuántas filas tiene, para no entrar a comprobarlo."""
        for clave, boton in self.tab_buttons.items():
            base = {filters.TODAS: "Todas", filters.DESCARGANDO: "Descargando",
                    filters.DESCARGADAS: "Descargadas",
                    filters.PROBLEMAS: "Con problemas"}[clave]
            cuantas = filters.contar(self._model, clave)
            boton.setText(f"{base} ({cuantas})" if cuantas else base)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Pulse Ingest")
        self.resize(1180, 700)
        # Un mínimo que quepa en cualquier portátil: sin esto, el mínimo lo
        # dictaba el contenido y podía superar la pantalla, con lo que Qt no
        # lograba colocar la ventana y peleaba con el gestor a cada redibujo.
        self.setMinimumSize(860, 520)

        self.model = QueueModel(self)
        self.paste_view = PasteView()
        self.review_view = ReviewView(self.model)

        self.library_view = LibraryView()

        self.stack = QStackedWidget()
        self.stack.addWidget(self.paste_view)      # 0
        self.stack.addWidget(self.review_view)     # 1
        self.stack.addWidget(self.library_view)    # 2
        # El reproductor es de la ventana, no de una pantalla: se escucha tanto
        # lo que aún no se ha subido como lo que ya está en Pulse, y los
        # controles tienen que seguir ahí al cambiar de vista.
        self.player = PlayerBar()
        self.review_view.player = self.player

        centro = QWidget()
        columna = QVBoxLayout(centro)
        columna.setContentsMargins(0, 0, 0, 0)
        columna.setSpacing(0)
        columna.addWidget(self.stack, 1)
        columna.addWidget(self.player)
        self.setCentralWidget(centro)

        escuchar = QShortcut(QKeySequence(Qt.Key_Space), self)
        escuchar.activated.connect(self.player.toggle)
        self.setStatusBar(QStatusBar())

        self.paste_view.start.connect(self._start)
        self.paste_view.library_button.clicked.connect(lambda: self._load_library())
        self.paste_view.catalog_button.clicked.connect(self._show_library)
        self.review_view.back.connect(lambda: self.stack.setCurrentIndex(0))
        self.review_view.library.connect(self._show_library)
        self.library_view.play.connect(self._play_stream)
        self.library_view.back.connect(self._leave_library)
        self.library_view.refresh.connect(
            lambda: self._load_library(then=LIBRARY, with_inbox=False))
        self.library_view.fix_year.connect(self._fix_album_year)
        self.library_view.set_album.connect(self._move_to_album)
        self.library_view.shelve.connect(self._shelve)
        self.review_view.cancel_button.clicked.connect(self._cancel)
        self.review_view.lookup_button.clicked.connect(self._lookup)
        self.review_view.send.connect(self._send)
        self.review_view.discard.connect(self._discard)
        self.model.dataChanged.connect(lambda *_: self._refresh_status())

        self.thread: QThread | None = None
        self.worker: Worker | None = None
        self.settings: Settings | None = None
        self.lookup_thread: QThread | None = None
        self.lookup_worker: LookupWorker | None = None
        self.publish_thread: QThread | None = None
        self.publish_worker: PublishWorker | None = None
        self.inbox_thread: QThread | None = None
        self.inbox_worker: InboxWorker | None = None
        self.shelf_thread: QThread | None = None
        self.shelf_worker: ShelfWorker | None = None
        self.catalog: Catalog | None = None
        self._index_by_url: dict[str, int] = {}
        # URLs de las que ya se avisó que no tienen fila. Sin esto, una cola
        # descolgada del motor se anuncia una vez por evento y ahoga el registro.
        self._huerfanas: set[str] = set()
        self._after_inbox = INBOX

        faltantes = missing_tools()
        if faltantes:
            self.statusBar().showMessage(
                f"Falta {' y '.join(faltantes)} — instálalo con: winget install Gyan.FFmpeg"
            )

    # --- ejecución ---------------------------------------------------------

    def _start(self) -> None:
        if self.thread is not None:
            return
        url_list = parse_urls(self.paste_view.urls.toPlainText())
        if not url_list.valid:
            QMessageBox.warning(self, "Sin URLs", "No hay ninguna URL válida que procesar.")
            return

        faltantes = missing_tools()
        if faltantes:
            QMessageBox.critical(
                self, "Falta un componente",
                f"No se encontró {' ni '.join(faltantes)}.\n\n"
                "Instálalo con:  winget install Gyan.FFmpeg",
            )
            return

        self.settings = self.paste_view.settings()
        problems = self.settings.validate()
        if problems:
            QMessageBox.warning(self, "Configuración", "\n".join(problems))
            return

        # Las filas existentes se conservan: así se puede encolar en varias tandas.
        offset = len(self.model.items)
        items = list(self.model.items) + [
            QueueItem(index=offset + i, url=url)
            for i, url in enumerate(url_list.valid, start=1)
        ]
        self.model.reset_items(items)
        self._reindex(items)

        self.stack.setCurrentIndex(1)
        self.paste_view.urls.clear()

        self.catalog = self._catalog_for(self.settings)

        self.thread = QThread(self)
        self.worker = Worker(self.settings, list(url_list.valid), self.catalog)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.event.connect(self._on_event)
        self.worker.finished.connect(self._on_finished)
        self.thread.start()
        self._refresh_status()

    def _reindex(self, items: list[QueueItem]) -> None:
        """Rehace el mapa url → fila con el que los eventos encuentran su sitio.

        Va en un método porque es el punto donde la tabla y el motor pueden
        dejar de hablar de la misma cola: quien reordene las filas tiene que
        pasar por aquí, y los avisos de fila perdida se olvidan a la vez que el
        mapa que los provocó.
        """
        self._index_by_url = {item.url: fila for fila, item in enumerate(items)}
        self._huerfanas.clear()

    def _row_for(self, event: Event) -> int | None:
        if event.url is None:
            return None
        return self._index_by_url.get(event.url)

    def _expand_row(self, event: Event) -> None:
        """Cambia la fila de una lista por una fila por canción.

        El motor solo sabe de la lista cuando ya la ha resuelto, así que la fila
        se crea con la URL de la lista y aquí se sustituye. Se mantiene su sitio
        en la cola para que encolar en varias tandas siga leyéndose en orden.
        """
        urls = (event.payload or {}).get("urls") or []
        fila = self._row_for(event)
        if fila is None or not urls:
            return

        items = list(self.model.items)
        # Las que ya estuvieran encoladas no se duplican: una misma canción
        # puede aparecer en dos listas, y la cola es por URL.
        conocidas = {item.url for i, item in enumerate(items) if i != fila}
        nuevas = [
            QueueItem(index=0, url=url) for url in urls if url not in conocidas
        ]
        items[fila:fila + 1] = nuevas

        for posicion, item in enumerate(items, start=1):
            item.index = posicion

        self.model.reset_items(items)
        self._reindex(items)
        self._log(f"lista expandida: {len(nuevas)} canciones")
        self.review_view.refresh_tabs()
        self._refresh_status()

    def _log(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.review_view.log.appendPlainText(f"{stamp}  {text}")

    def _on_event(self, event: Event) -> None:
        # El progreso llegaría decenas de veces por segundo; sería ilegible.
        if event.kind != "progreso":
            prefix = f"[{event.index}] " if event.index else ""
            detail = event.message or (event.stage.value if event.stage else "")
            self._log(f"{prefix}{detail}".strip())

        if event.kind == "expandida":
            self._expand_row(event)
            return

        row = self._row_for(event)
        if row is None:
            if event.kind in ("resumen", "fatal", "aviso"):
                self.statusBar().showMessage(event.message or "")
            elif event.url and event.url not in self._huerfanas:
                # Un evento sin fila significa que la tabla y el motor están
                # hablando de dos colas distintas. Tragárselo en silencio es lo
                # que dejaba el registro avanzando mientras la tabla se quedaba
                # clavada, sin nada a la vista que lo delatara.
                self._huerfanas.add(event.url)
                self._log(f"⚠ sin fila para {event.url} — la tabla dejó de seguir esta descarga")
                self.review_view.log.setVisible(True)
            return

        item = self.model.items[row]
        if event.kind == "progreso":
            item.stage = "descargando"
            item.percent = event.payload.get("percent")
            item.speed = event.payload.get("speed")
            item.eta = event.payload.get("eta")
        elif event.kind == "estado":
            if event.stage is not None:
                item.stage = event.stage.value
                if event.stage is Stage.FAILED:
                    item.error = event.message
                    item.percent = None
                    # Un error sin explicación a la vista no sirve de nada.
                    self.review_view.log.setVisible(True)
                elif event.stage is Stage.SKIPPED:
                    item.error = event.message
                    item.percent = None
                elif event.stage is Stage.DONE:
                    item.percent = 100.0
            elif event.message:
                item.stage = event.message

        if event.kind == "estado" and event.stage is Stage.DONE:
            item.record = self._record_from_payload(event)
            # Enfocar la recién terminada evita tener que buscarla a mano.
            self.review_view.select_row(row)

        self.model.touch_row(row)
        self._refresh_status()

    def _record_from_payload(self, event: Event):
        """Reconstruye la ficha desde el evento cuando no llega el objeto."""
        from pulse_dl.models import TrackRecord

        payload = event.payload
        return TrackRecord(
            url=event.url or "",
            title=payload.get("title") or "",
            artist=payload.get("artist"),
            album=payload.get("album"),
            year=payload.get("year"),
            duration=payload.get("duration") or 0,
            bitrate=payload.get("bitrate"),
            codec=payload.get("codec"),
            file_name=payload.get("fileName") or "",
            file_path=Path(payload["filePath"]) if payload.get("filePath") else None,
            source_id=payload.get("sourceId"),
            source_uploader=payload.get("sourceUploader"),
            source_bitrate=payload.get("sourceBitrate"),
            size_bytes=payload.get("sizeBytes") or 0,
            needs_review=payload.get("needsReview", False),
            notes=list(payload.get("notes") or []),
        )

    def _on_finished(self, result) -> None:
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait()
        self.thread = None
        self.worker = None
        # Persistir aquí es lo que permite recuperar la tanda tras cerrar.
        self._remember(self.model.records())
        if result is not None:
            self.statusBar().showMessage(result.summary)
        self._refresh_status()

    def _cancel(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.statusBar().showMessage("Deteniendo tras la descarga en curso…")

    def _refresh_status(self) -> None:
        total = len(self.model.items)
        done = sum(1 for i in self.model.items if i.record is not None)
        self.review_view.status.setText(f"{done}/{total} descargadas")

        # El resumen se recalcula con cada edición de la tabla: corriges un año
        # y la casilla de «incompletas» baja al momento, sin volver a comprobar.
        settings = self.settings or self.paste_view.settings()
        self.review_view.summary.show_report(
            readiness.review(self.model.records(), settings.audio_dir, self.catalog)
        )
        self.review_view.summary.show_catalog(
            f"catálogo · {self.catalog.summary}" if self.catalog
            else "sin catálogo · pulsa «Sincronizar con Pulse»"
        )

    # --- biblioteca ---------------------------------------------------------

    def _load_library(self, *, then: str = INBOX, with_inbox: bool = True) -> None:
        """Trae a la tabla lo que falta por subir. Nada de lo ya publicado.

        La lista no sale de ningún registro local: sale de cruzar la carpeta con
        lo que la API dice tener. Por eso lo que ya está subido no aparece —no
        hay nada que hacer con ello— y por eso no puede desincronizarse.

        `then` dice a qué pantalla ir cuando vuelva el hilo. La misma consulta
        alimenta las dos —bandeja y biblioteca salen del mismo viaje—, así que
        lo único que cambia es dónde se aterriza. `with_inbox` en falso pide
        solo el catálogo, para quien únicamente va a mirar la biblioteca.
        """
        if self.inbox_thread is not None:
            return

        self._after_inbox = then
        # Los ajustes del lote en marcha mandan sobre los de la pantalla de
        # pegar: la carpeta de allí puede haber cambiado desde que empezó la
        # tanda, y escanear otra carpeta respondería sobre archivos que no son
        # los que se están bajando ahora.
        settings = self.settings or self.paste_view.settings()
        settings.ensure_dirs()

        # Consultar la API y medir el audio no pueden pasar en este hilo: la
        # ventana dejaría de responder mientras tanto, que es exactamente lo que
        # hacía antes. Se lanza aparte y se pinta cuando vuelve.
        self.paste_view.library_button.setEnabled(False)
        self.paste_view.catalog_button.setEnabled(False)
        self.statusBar().showMessage("Consultando Pulse…")

        self.inbox_thread = QThread(self)
        self.inbox_worker = InboxWorker(settings, with_inbox=with_inbox)
        self.inbox_worker.moveToThread(self.inbox_thread)
        self.inbox_thread.started.connect(self.inbox_worker.run)
        self.inbox_worker.finished.connect(self._on_inbox_loaded)
        self.inbox_thread.start()

    def _on_inbox_loaded(self, catalogo, registros, error: str) -> None:
        """Pinta la bandeja que trajo el hilo."""
        if self.inbox_thread is not None:
            self.inbox_thread.quit()
            self.inbox_thread.wait()
        self.inbox_thread = None
        self.inbox_worker = None
        self.paste_view.library_button.setEnabled(True)
        self.paste_view.catalog_button.setEnabled(True)
        self.statusBar().clearMessage()

        destino = self._after_inbox
        self._after_inbox = INBOX
        settings = self.settings or self.paste_view.settings()

        if error:
            self._log(f"no se pudo cargar la bandeja: {error}")
            QMessageBox.warning(
                self, "Sin conexión con Pulse",
                f"{error}\n\nSin saber qué tiene la API no se puede decir qué "
                "falta por subir. Comprueba que pulse-api está levantada y que "
                "PULSE_ADMIN_TOKEN está puesto."
            )
            return

        self.catalog = catalogo
        # La biblioteca sale del mismo viaje: pedirla otra vez sería consultar
        # dos veces lo mismo para pintar dos tablas del mismo dato.
        self.library_view.set_tracks(catalogo.tracks, list(catalogo.albums.values()))

        # Los ajustes del lote en marcha no se pisan: describen lo que se está
        # bajando ahora mismo, y cambiarlos a media tanda dejaba a `_remember` y
        # al resumen mirando una carpeta distinta de la que recibe el audio.
        if self.thread is None:
            self.settings = settings
        if registros:
            self._fill_inbox(registros, settings)

        if destino == LIBRARY:
            self.stack.setCurrentIndex(2)
            self.statusBar().showMessage(catalogo.summary)
            return

        if registros is None:
            # Solo se pidió el catálogo: no hay nada que decir sobre la bandeja,
            # y afirmar que no falta nada por subir sería inventárselo.
            self.statusBar().showMessage(catalogo.summary)
            return

        if not registros:
            # No se navega a ninguna parte: «Ver qué falta subir» y
            # «Biblioteca» son dos botones y tienen que llevar a dos sitios
            # distintos. Llevar este al catálogo cuando no falta nada los
            # volvía indistinguibles. La respuesta —que no hay nada pendiente—
            # cabe en la barra de estado, y el catálogo está a un clic del
            # botón que lo anuncia.
            mensaje = f"Nada pendiente: la carpeta ya está entera en Pulse · {catalogo.summary}"
            self.statusBar().showMessage(mensaje)
            self._log(mensaje)
            return

        self.stack.setCurrentIndex(1)
        # Con un lote en marcha la selección la lleva el motor, que va enfocando
        # cada canción al terminarla. Saltar a la primera fila se la arrebataría.
        if self.thread is None:
            self.review_view.select_row(0)

        mensaje = inbox.summary(registros, self.catalog)
        self._log(mensaje)
        self.statusBar().showMessage(mensaje)

    def _fill_inbox(self, registros: list, settings: Settings) -> None:
        """Vuelca en la mesa de revisión lo que falta por subir.

        Se llena aunque se vaya a aterrizar en la biblioteca: el trabajo ya está
        hecho —la consulta y la medición son lo caro— y así volver de una
        pantalla a otra no obliga a repetir el viaje.

        Lo que no hace, y antes sí, es reemplazar la cola. `inbox.scan` solo
        conoce archivos que ya están en el disco, así que las canciones que aún
        no se han bajado no salen en su lista: reconstruir la tabla con ella
        borraba la tanda en marcha y dejaba solo lo que hubiera dado tiempo a
        descargar. Y con las filas se iba `_index_by_url`, de modo que los
        eventos del motor —que seguía bajando— ya no encontraban su sitio: el
        registro avanzaba y la tabla se quedaba clavada.
        """
        if self.thread is not None:
            # Consultar la biblioteca no puede tocar una cola viva. La bandeja
            # es además una foto que caduca con la siguiente canción que acabe,
            # así que la respuesta honesta es no pintarla todavía.
            self._log(f"bandeja: {len(registros)} por subir · se verá al terminar la tanda")
            return

        # Sobrevive lo que la bandeja no puede conocer: una tanda detenida a
        # medias —o que falló— deja filas que nunca llegaron a ser un archivo, y
        # `inbox.scan` solo sabe mirar la carpeta. Del resto manda la bandeja,
        # que es quien acaba de cruzar el disco con la API.
        conservadas = [i for i in self.model.items if i.stage in filters.EN_CURSO]
        conocidas = {i.url for i in conservadas}

        items = conservadas + [
            QueueItem(index=0, url=r.url, stage="completado", percent=100.0, record=r)
            for r in registros if r.url not in conocidas
        ]
        for posicion, item in enumerate(items, start=1):
            item.index = posicion

        self.model.reset_items(items)
        self._reindex(items)
        self.review_view.refresh_tabs()
        self._refresh_status()

        # Una ficha puede tener la portada de su disco al lado y no saberlo:
        # `cover_path` solo se rellena cuando `enrich` llega a descargarla. Sin
        # esto, el panel de detalle la enseña vacía aunque el archivo esté ahí.
        inbox.adoptar_portadas(registros, settings.covers_dir)

    def _show_library(self) -> None:
        """Enseña lo que hay en Pulse. Si aún no se ha consultado, lo consulta.

        Pide solo el catálogo, que es lo único que esta pantalla pinta. Traer
        también la bandeja costaba un ffprobe por archivo de la carpeta en cada
        clic, para alimentar una tabla que no se estaba mirando.
        """
        if self.catalog is None:
            self._log("cargando la biblioteca desde Pulse…")
            self._load_library(then=LIBRARY, with_inbox=False)
            return
        self.stack.setCurrentIndex(2)

    def _leave_library(self) -> None:
        """Vuelve de la biblioteca a donde haya algo que hacer.

        Volver siempre a la mesa de revisión dejaba en una tabla vacía a quien
        había entrado sin nada pendiente, que es el caso normal.
        """
        self.stack.setCurrentIndex(1 if self.model.rowCount() else 0)

    def _fix_album_year(self, datos) -> None:
        """Pone el año al disco y saca de la espera lo que solo esperaba eso."""
        pista, año = datos
        if not pista.album_id:
            QMessageBox.warning(self, "Sin disco", "Esa pista no tiene álbum asociado.")
            return
        try:
            respuesta = publish.set_album_year(
                pista.album_id, año, token=publish.token_from_env()
            )
        except (publish.MissingToken, RuntimeError) as error:
            QMessageBox.warning(self, "No se pudo corregir", str(error))
            return

        publicadas = respuesta.get("published", 0)
        self._log(f"[año] {respuesta.get('title')} → {año} · {publicadas} publicadas")
        QMessageBox.information(
            self, "Disco corregido",
            f"«{respuesta.get('title')}» ahora es de {año}.\n\n"
            f"{publicadas} pista(s) salieron de la espera y ya están en el catálogo."
        )
        # La biblioteca acaba de cambiar: releerla es lo único honesto. Se vuelve
        # a ella, que es desde donde se pidió el año: aterrizar en la mesa de
        # revisión sacaba de la pantalla a quien acababa de rescatar una pista.
        self._load_library(then=LIBRARY, with_inbox=False)

    def _shelve(self) -> None:
        """Agrupa en «Inéditos» las pistas que no pertenecen a ningún disco."""
        if self.shelf_thread is not None:
            return
        self.library_view.shelf_button.setEnabled(False)
        self.statusBar().showMessage("Mirando qué pistas están sueltas…")
        self._run_shelf(None)

    def _run_shelf(self, grupos: list | None) -> None:
        self.shelf_thread = QThread(self)
        self.shelf_worker = ShelfWorker(grupos)
        self.shelf_worker.moveToThread(self.shelf_thread)
        self.shelf_thread.started.connect(self.shelf_worker.run)
        self.shelf_worker.finished.connect(self._on_shelved)
        self.shelf_thread.start()

    def _on_shelved(self, grupos, informe, error: str) -> None:
        if self.shelf_thread is not None:
            self.shelf_thread.quit()
            self.shelf_thread.wait()
        self.shelf_thread = None
        self.shelf_worker = None
        self.library_view.shelf_button.setEnabled(True)
        self.statusBar().clearMessage()

        if error:
            self._log(f"no se pudo agrupar: {error}")
            QMessageBox.warning(self, "No se pudo agrupar", error)
            return

        # Segundo viaje: ya se aplicó, solo queda contarlo.
        if informe is not None:
            self._log(f"[inéditos] {informe.summary}")
            for etiqueta, motivo in informe.failed:
                self._log(f"[inéditos] ✗ {etiqueta} — {motivo}")
            QMessageBox.information(self, "Agrupadas", informe.summary)
            self._load_library(then=LIBRARY, with_inbox=False)
            return

        if not grupos:
            QMessageBox.information(
                self, "Nada que agrupar",
                "No hay ninguna pista suelta: todas las que esperan pertenecen a "
                "un disco de verdad y lo que les falta es el año."
            )
            return

        # Primer viaje: no se ha escrito nada todavía. Esto cambia datos ya
        # publicados, así que se enseña entero antes de tocar nada.
        detalle = []
        ya_publicadas = 0
        for grupo in sorted(grupos, key=lambda g: g.artist_name):
            if grupo.target_existed:
                donde = "en su «Inéditos», que ya existe"
            else:
                donde = "con la foto del artista" if grupo.cover_url else "sin portada"
            detalle.append(f"{grupo.artist_name} · «{grupo.album_title}» "
                           f"({grupo.year}) · {len(grupo.tracks)} pistas · {donde}")
            for pista in grupo.tracks:
                # Marcar las que ya están en el catálogo: mover una publicada se
                # nota en la app de música al momento, y no es lo mismo que
                # rescatar algo que nadie veía.
                marca = "  (ya publicada)" if pista.get("isPublished") else ""
                ya_publicadas += 1 if pista.get("isPublished") else 0
                detalle.append(f"      {pista.get('title')}{marca}")

        total = sum(len(g.tracks) for g in grupos)
        confirmar = QMessageBox(self)
        confirmar.setWindowTitle("Agrupar en «Inéditos»")
        confirmar.setIcon(QMessageBox.Question)
        aviso = (f"\n\n{ya_publicadas} de ellas ya están publicadas: cambiarán de "
                 "disco en la app de música." if ya_publicadas else "")
        confirmar.setText(
            f"Se agruparán {total} pistas sueltas en {len(grupos)} disco(s) "
            f"«Inéditos», uno por artista.{aviso}"
        )
        confirmar.setDetailedText("\n".join(detalle))
        confirmar.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        confirmar.setDefaultButton(QMessageBox.No)
        if confirmar.exec() != QMessageBox.Yes:
            self._log("agrupado cancelado: no se envió nada")
            return

        self.library_view.shelf_button.setEnabled(False)
        self.statusBar().showMessage("Agrupando…")
        self._run_shelf(grupos)

    def _move_to_album(self, datos) -> None:
        """Mete una pista suelta en un disco que ya existe.

        Es el arreglo que le faltaba a las que no tienen álbum: «Poner año…» no
        les sirve —no hay disco al que fechárselo— y hasta ahora la única salida
        era la línea de comandos.
        """
        pista, album = datos
        publicar = bool(album.get("year"))
        try:
            publish.set_track_album(
                pista.slug, album["id"], publicar=publicar, token=publish.token_from_env()
            )
        except (publish.MissingToken, RuntimeError) as error:
            QMessageBox.warning(self, "No se pudo mover", str(error))
            return

        destino = album.get("title")
        self._log(f"[disco] {pista.title} → {destino}"
                  + (" · publicada" if publicar else " · sigue en espera, al disco le falta el año"))

        if publicar:
            QMessageBox.information(
                self, "Pista movida",
                f"«{pista.title}» ya está en «{destino}» y ha entrado al catálogo."
            )
        else:
            QMessageBox.information(
                self, "Pista movida",
                f"«{pista.title}» ya está en «{destino}», pero sigue en espera "
                f"porque ese disco no tiene año.\n\nSelecciona ahora cualquier "
                "pista suya y pulsa «Poner año…»."
            )

        # La biblioteca acaba de cambiar: releerla es lo único honesto.
        self._load_library(then=LIBRARY, with_inbox=False)

    def _play_stream(self, url: str, etiqueta: str) -> None:
        """Escuchar desde la API: no hace falta tener el archivo en disco."""
        self.player.load(url, etiqueta)
        self.player.toggle()

    def _remember(self, registros: list) -> None:
        """Guarda lo tecleado a mano. Un fallo aquí no debe tumbar la sesión.

        Solo se recuerda lo que aún no está subido: en cuanto una pista entra en
        la API, su borrador deja de tener sentido y `prune` lo retira.
        """
        if not self.settings:
            return
        try:
            borradores = inbox.Drafts(self.settings.drafts_path)
            borradores.remember(registros)
            borradores.prune(p.name for p in self.settings.audio_dir.glob("*.*"))
            borradores.save()
        except Exception as error:  # noqa: BLE001
            self._log(f"no se pudieron guardar los borradores: {error}")

    # --- catálogo de Pulse --------------------------------------------------

    def _catalog_for(self, settings: Settings) -> Catalog | None:
        """Lee el catálogo publicado. Que falte nunca impide trabajar."""
        if not settings.use_catalog:
            return None
        # Se pregunta a la API, no a un archivo. Un snapshot de hace una hora no
        # sabe lo que se subió después, y creerle es lo que hacía reenviar
        # pistas ya subidas. La consulta es local y devuelve en milisegundos.
        try:
            token = publish.token_from_env()
            catalogo = Catalog.from_admin_payload(
                Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
            )
        except (CatalogUnavailable, publish.MissingToken) as error:
            self._log(f"sin catálogo de Pulse: {error}")
            return None

        self._log(f"catálogo de Pulse: {catalogo.summary}")
        return catalogo

    # --- sincronizar y comprobar -------------------------------------------


    def _send(self) -> None:
        """Sube a la API lo que aún no está publicado."""
        if self.publish_thread is not None:
            return
        settings = self.settings or self.paste_view.settings()
        self.settings = settings

        if self.catalog is None:
            self.catalog = self._catalog_for(settings)

        registros = self.model.records()
        nuevas = publish.pending_upload(
            [r for r in registros if r.selected and r.file_path and Path(r.file_path).is_file()],
            self.catalog,
        )
        if not nuevas:
            QMessageBox.information(
                self, "Nada que publicar",
                "Todo lo que tienes seleccionado ya está en Pulse.\n\n"
                "Si quieres reenviarlo de todas formas, usa la línea de comandos:\n"
                "  python -m pulse_dl.publicar --todo"
            )
            return

        # Antes de gastar ancho de banda conviene enseñar qué se va a subir y
        # cuánto pesa: una tanda son megabytes y minutos.
        peso = sum(Path(r.file_path).stat().st_size for r in nuevas) / (1024 * 1024)
        listado = "\n".join(f"   · {r.artist} — {r.title}" for r in nuevas[:12])
        if len(nuevas) > 12:
            listado += f"\n   … y {len(nuevas) - 12} más"

        confirmar = QMessageBox.question(
            self, "Publicar en Pulse",
            f"Se subirán {len(nuevas)} pistas ({peso:.0f} MB):\n\n{listado}\n\n¿Continuar?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if confirmar != QMessageBox.Yes:
            return

        self.review_view.busy(True)
        self.review_view.log.setVisible(True)
        self._log(f"publicando {len(nuevas)} pistas…")

        self.publish_thread = QThread(self)
        self.publish_worker = PublishWorker(nuevas, settings, self.catalog, True)
        self.publish_worker.moveToThread(self.publish_thread)
        self.publish_thread.started.connect(self.publish_worker.run)
        self.publish_worker.progress.connect(self._on_publish_progress)
        self.publish_worker.finished.connect(self._on_publish_finished)
        self.publish_thread.start()

    def _on_publish_progress(self, indice: int, total: int, etiqueta: str) -> None:
        self._log(f"[publicar] {indice}/{total} {etiqueta}")
        self.statusBar().showMessage(f"Publicando {indice}/{total} · {etiqueta}")

    def _on_publish_finished(self, informe, error: str) -> None:
        if self.publish_thread is not None:
            self.publish_thread.quit()
            self.publish_thread.wait()
        self.publish_thread = None
        self.publish_worker = None
        self.review_view.busy(False)

        if error:
            self._log(f"no se pudo publicar: {error}")
            QMessageBox.warning(self, "No se pudo publicar", error)
            return

        for etiqueta in informe.published:
            self._log(f"[publicar] ✓ {etiqueta}")
        for etiqueta, falta in informe.pending:
            self._log(f"[publicar] ⏳ {etiqueta} — en espera, le falta {', '.join(falta)}")
        for etiqueta, motivo in informe.failed:
            self._log(f"[publicar] ✗ {etiqueta} — {motivo}")

        # Lo subido acaba de cambiar el catálogo, y de él salen el resumen y el
        # cálculo de qué queda por publicar.
        self._remember(self.model.records())
        self.catalog = None
        self._load_library()

        mensaje = QMessageBox(self)
        mensaje.setWindowTitle("Publicado")
        mensaje.setIcon(QMessageBox.Warning if informe.failed else QMessageBox.Information)
        mensaje.setText(informe.summary)
        if informe.pending or informe.failed:
            detalle = "\n".join(
                [f"En espera: {e} (falta {', '.join(f)})" for e, f in informe.pending]
                + [f"Error: {e} — {m}" for e, m in informe.failed]
            )
            mensaje.setDetailedText(detalle)
        mensaje.exec()

    def _discard(self) -> None:
        """Borra de disco lo descargado que aún no está en Pulse."""
        settings = self.settings or self.paste_view.settings()
        self.settings = settings

        if self.catalog is None:
            self.catalog = self._catalog_for(settings)
        if not self.catalog:
            QMessageBox.warning(
                self, "Hace falta el catálogo",
                "Sin saber qué está publicado no se puede descartar nada sin "
                "riesgo.\n\nPulsa «Sincronizar» primero."
            )
            return

        # Solo sobre lo resaltado en la tabla. Nunca sobre «todo lo que no está
        # publicado»: un botón que borra cuarenta archivos porque no habías
        # seleccionado nada es una trampa, no una función.
        objetivo = self.review_view.selected_records()
        if not objetivo:
            QMessageBox.information(
                self, "Selecciona qué descartar",
                "Marca en la tabla las filas que quieras borrar y vuelve a pulsar.\n\n"
                "Clic para una · Ctrl+clic para añadir · Mayús+clic para un rango.\n"
                "También sirve la tecla Supr."
            )
            return

        sobrantes = discard.discardable(objetivo, self.catalog)
        if not sobrantes:
            QMessageBox.information(
                self, "Nada que descartar",
                "Lo que has seleccionado ya está publicado en Pulse.\n\n"
                "Descartar solo borra lo que aún no ha entrado; para quitar algo "
                "del catálogo hay que despublicarlo en la API."
            )
            return

        peso = sum(
            Path(r.file_path).stat().st_size for r in sobrantes
            if r.file_path and Path(r.file_path).is_file()
        ) / (1024 * 1024)

        if len(sobrantes) == 1:
            pista = sobrantes[0]
            cuerpo = (f"Se borrará de tu disco:\n\n"
                      f"   {pista.artist or '?'} — {pista.title}\n"
                      f"   {pista.file_name}  ({peso:.1f} MB)")
        else:
            listado = "\n".join(f"   · {r.artist or '?'} — {r.title}" for r in sobrantes[:15])
            if len(sobrantes) > 15:
                listado += f"\n   … y {len(sobrantes) - 15} más"
            cuerpo = f"Se borrarán {len(sobrantes)} pistas ({peso:.0f} MB) de tu disco:\n\n{listado}"

        confirmar = QMessageBox.question(
            self, "Descartar del disco",
            f"{cuerpo}\n\nEsto no se puede deshacer. ¿Continuar?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,   # por defecto, no
        )
        if confirmar != QMessageBox.Yes:
            return

        # Las fichas de la tabla saben su álbum; las reconstruidas del nombre del
        # archivo no. Sin esto, descartar una pista se llevaría por delante la
        # carátula de un disco cuyas otras pistas se quedan.
        informe = discard.run(sobrantes, settings, self.catalog,
                              remaining=self.model.records())
        for etiqueta in informe.discarded:
            self._log(f"[descartar] {etiqueta}")
        for etiqueta, motivo in informe.failed:
            self._log(f"[descartar] ✗ {etiqueta} — {motivo}")

        self._load_library()
        self.statusBar().showMessage(informe.summary)
        QMessageBox.information(self, "Descartado", informe.summary)


    def _lookup(self) -> None:
        if self.lookup_thread is not None:
            return
        settings_previos = self.settings or self.paste_view.settings()
        if self.catalog is None:
            self.catalog = self._catalog_for(settings_previos)
        pendientes = [
            r for r in self.model.records()
            if r.selected and needs_lookup(r, settings_previos.covers_dir, self.catalog)
        ]
        if not pendientes:
            QMessageBox.information(self, "Nada que buscar",
                                    "Todas las pistas seleccionadas ya tienen álbum y año.")
            return

        settings = self.settings or self.paste_view.settings()
        settings.covers_dir.mkdir(parents=True, exist_ok=True)

        self.review_view.lookup_button.setEnabled(False)
        self.review_view.log.setVisible(True)
        self._log(f"consultando MusicBrainz para {len(pendientes)} pistas "
                  f"(1 por segundo)…")

        self.lookup_thread = QThread(self)
        self.lookup_worker = LookupWorker(pendientes, settings.covers_dir, self.catalog)
        self.lookup_worker.moveToThread(self.lookup_thread)
        self.lookup_thread.started.connect(self.lookup_worker.run)
        self.lookup_worker.progress.connect(self._on_lookup_progress)
        self.lookup_worker.finished.connect(self._on_lookup_finished)
        self.lookup_thread.start()

    def _on_lookup_progress(self, index: int, text: str) -> None:
        self._log(f"[metadata] {text}")

    def _on_lookup_finished(self, report) -> None:
        if self.lookup_thread is not None:
            self.lookup_thread.quit()
            self.lookup_thread.wait()
        self.lookup_thread = None
        self.lookup_worker = None
        self.review_view.lookup_button.setEnabled(True)

        # Las fichas se editaron en su sitio: hay que repintar toda la tabla.
        for row in range(len(self.model.items)):
            self.model.touch_row(row)
        self.review_view._refresh_detail()
        # El álbum, el año y la portada recién encontrados deben sobrevivir.
        self._remember(self.model.records())
        if report is not None:
            self._log(f"[metadata] {report.summary}")
            self.statusBar().showMessage(report.summary)
        self._refresh_status()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Pulse Ingest")
    # Una sola hoja de estilo para toda la app: Qt por defecto mezcla en Windows
    # bordes de tres épocas distintas, y los colores sueltos por widget se iban
    # separando entre sí a cada cambio.
    app.setStyleSheet(theme.STYLESHEET)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
