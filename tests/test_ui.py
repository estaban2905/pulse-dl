"""Prueba de humo de la mesa de trabajo, sin abrir ventana ni tocar la red."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from pulse_dl import rescatar
from pulse_dl.catalog import Catalog
from pulse_dl.models import QueueItem, TrackRecord
from ui.main import LIBRARY, MainWindow
from ui.table import COL_ALBUM, COL_ARTIST, COL_CHECK, COL_WARN, COL_YEAR

app = QApplication.instance() or QApplication([])

PASTE, REVIEW, CATALOG = 0, 1, 2

CATALOG_PAYLOAD = {
    "tracks": [{
        "slug": "harry-styles-adore-you", "title": "Adore You",
        "artistId": "a1", "artistName": "Harry Styles", "albumId": "al1",
        "duration": 207, "isPublished": True,
    }],
    "albums": [{
        "id": "al1", "slug": "harry-styles-fine-line", "title": "Fine Line",
        "artistId": "a1", "artistName": "Harry Styles", "year": 2019,
    }],
}


def _catalog() -> Catalog:
    return Catalog.from_admin_payload(CATALOG_PAYLOAD)


def _window_with_rows() -> MainWindow:
    window = MainWindow()
    items = [
        QueueItem(index=1, url="https://example.com/1", stage="completado",
                  record=TrackRecord(url="https://example.com/1",
                                     title="No Surprises", artist="Radiohead",
                                     duration=227, bitrate=192, codec="MP3",
                                     file_name="radiohead-no-surprises.mp3",
                                     needs_review=True)),
        QueueItem(index=2, url="https://example.com/2", stage="descargando"),
    ]
    window.model.reset_items(items)
    return window


def test_window_builds() -> None:
    window = _window_with_rows()
    assert window.model.rowCount() == 2
    # La tabla ve el filtro, no el modelo: filtrar quitando filas del modelo
    # perdería lo escondido y rompería los índices con los que el motor informa
    # del progreso. Sin filtro puesto, enseña lo mismo.
    assert window.review_view.table.model() is window.review_view.proxy
    assert window.review_view.proxy.sourceModel() is window.model
    assert window.review_view.proxy.rowCount() == 2


def test_the_two_buttons_do_not_lead_to_the_same_place() -> None:
    """Dos botones distintos tienen que llevar a dos sitios distintos.

    «Ver qué falta subir» sin nada pendiente no debe acabar en el catálogo: si
    lo hace, es indistinguible de «Biblioteca» y sobra uno de los dos.
    """
    window = MainWindow()
    window.stack.setCurrentIndex(PASTE)

    # «Ver qué falta subir» sin pendientes: informa y te deja donde estabas.
    window._on_inbox_loaded(_catalog(), [], "")
    assert window.stack.currentIndex() == PASTE
    assert "Nada pendiente" in window.statusBar().currentMessage()

    # «Biblioteca», el mismo estado: sí abre el catálogo.
    window._after_inbox = LIBRARY
    window._on_inbox_loaded(_catalog(), [], "")
    assert window.stack.currentIndex() == CATALOG
    assert window.library_view._pistas, "la biblioteca se abrió vacía"


def test_the_catalog_button_works_before_any_query() -> None:
    """El botón de la pantalla inicial no puede depender de haber consultado ya."""
    window = MainWindow()
    lanzado = {}
    window._load_library = lambda **kw: lanzado.update(kw)

    window.paste_view.catalog_button.click()

    assert lanzado.get("then") == LIBRARY


def test_asking_for_the_catalog_lands_on_the_catalog() -> None:
    """Aunque haya pendientes, pedir biblioteca no debe desviar a la bandeja."""
    window = MainWindow()
    window._after_inbox = LIBRARY
    registro = TrackRecord(url="local://x.mp3", title="Suelta", artist="Alguien",
                           duration=100, file_name="x.mp3")
    window._on_inbox_loaded(_catalog(), [registro], "")

    assert window.stack.currentIndex() == CATALOG
    # La bandeja se llenó igual: volver no debe repetir la consulta.
    assert window.model.rowCount() == 1


def test_pending_tracks_still_open_the_review_table() -> None:
    """El camino de siempre no cambia: hay trabajo, se abre la mesa."""
    window = MainWindow()
    registro = TrackRecord(url="local://x.mp3", title="Suelta", artist="Alguien",
                           duration=100, file_name="x.mp3")
    window._on_inbox_loaded(_catalog(), [registro], "")

    assert window.stack.currentIndex() == REVIEW
    assert window.model.rowCount() == 1


def test_leaving_the_catalog_goes_where_there_is_work() -> None:
    """Volver a una mesa vacía era el otro callejón sin salida."""
    window = MainWindow()
    window.stack.setCurrentIndex(CATALOG)
    window._leave_library()
    assert window.stack.currentIndex() == PASTE, "volvió a una tabla vacía"

    window.model.reset_items([QueueItem(index=1, url="u", stage="completado")])
    window.stack.setCurrentIndex(CATALOG)
    window._leave_library()
    assert window.stack.currentIndex() == REVIEW


def test_a_failed_query_does_not_move_you() -> None:
    """Si la API no responde, no se navega a una biblioteca vacía."""
    from PySide6.QtWidgets import QMessageBox

    # El aviso es modal: sin interceptarlo, la prueba se queda esperando un
    # clic que en una terminal no va a llegar nunca.
    avisos = []
    original = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: avisos.append(a))
    try:
        window = MainWindow()
        window.stack.setCurrentIndex(PASTE)
        window._after_inbox = LIBRARY
        window._on_inbox_loaded(None, [], "pulse-api no responde")
    finally:
        QMessageBox.warning = original

    assert avisos, "no se avisó del fallo"
    assert window.stack.currentIndex() == PASTE


def _window_mid_batch() -> MainWindow:
    """Una ventana como la deja una tanda a medias: una hecha, tres sin archivo."""
    from PySide6.QtCore import QThread

    window = MainWindow()
    items = [
        QueueItem(index=1, url="https://example.com/1", stage="completado", percent=100.0,
                  record=TrackRecord(url="https://example.com/1", title="Una",
                                     artist="Alguien", duration=100,
                                     file_name="Alguien - Una.mp3")),
        QueueItem(index=2, url="https://example.com/2", stage="descargando", percent=40.0),
        QueueItem(index=3, url="https://example.com/3", stage="esperando"),
        QueueItem(index=4, url="https://example.com/4", stage="esperando"),
    ]
    window.model.reset_items(items)
    window._reindex(items)
    # Sin arrancar: lo que se prueba es que la ventana sepa que el motor sigue
    # vivo, no lo que el motor haga.
    window.thread = QThread(window)
    return window


def _bandeja() -> list[TrackRecord]:
    """Lo que `inbox.scan` vería a mitad de tanda: solo lo que ya es un archivo."""
    return [TrackRecord(url="local://Alguien - Una.mp3", title="Una", artist="Alguien",
                        duration=100, file_name="Alguien - Una.mp3")]


def test_looking_at_the_library_does_not_erase_the_queue() -> None:
    """Consultar la biblioteca no puede tocar una tanda en marcha.

    `inbox.scan` solo conoce archivos que ya están en el disco, así que las
    canciones que aún no se han bajado no salen en su lista. Reconstruir la
    tabla con ella borraba las pendientes y dejaba únicamente lo que hubiera
    dado tiempo a descargar.
    """
    window = _window_mid_batch()

    window._on_inbox_loaded(_catalog(), _bandeja(), "")

    assert window.model.rowCount() == 4, "la biblioteca se llevó por delante la cola"
    assert [i.url for i in window.model.items] == [
        "https://example.com/1", "https://example.com/2",
        "https://example.com/3", "https://example.com/4",
    ]


def test_the_engine_keeps_finding_its_row_after_a_library_visit() -> None:
    """El registro y la tabla tienen que seguir hablando de la misma cola.

    Con las filas se rehacía `_index_by_url`, y los eventos de las descargas en
    curso dejaban de encontrar su sitio: se descartaban en silencio, así que el
    registro seguía avanzando mientras la tabla se quedaba clavada.
    """
    from pulse_dl.events import Event, Stage

    window = _window_mid_batch()
    window._on_inbox_loaded(_catalog(), _bandeja(), "")

    window._on_event(Event(kind="estado", index=3, url="https://example.com/3",
                           stage=Stage.DOWNLOADING))

    assert window._index_by_url.get("https://example.com/3") == 2
    assert window.model.items[2].stage == "descargando", "el evento se perdió por el camino"


def test_an_event_without_a_row_is_said_out_loud() -> None:
    """Tragarse el evento en silencio es lo que hacía el fallo invisible."""
    window = _window_mid_batch()
    window.thread = None
    window.review_view.log.clear()

    from pulse_dl.events import Event, Stage

    window._on_event(Event(kind="estado", url="https://example.com/desconocida",
                           stage=Stage.DOWNLOADING))

    assert "sin fila" in window.review_view.log.toPlainText()


def test_when_the_batch_ends_the_inbox_takes_over() -> None:
    """Sin tanda viva, la bandeja manda sobre lo que ya es un archivo.

    Lo que nunca llegó a bajarse sobrevive igualmente: la bandeja mira la
    carpeta, así que de esas filas no sabe nada y no puede responder por ellas.
    """
    window = _window_mid_batch()
    window.thread = None          # la tanda terminó o se detuvo

    window._on_inbox_loaded(_catalog(), _bandeja(), "")

    urls = [i.url for i in window.model.items]
    assert "https://example.com/3" in urls, "se perdió una pendiente sin descargar"
    assert "local://Alguien - Una.mp3" in urls, "la bandeja no llegó a la tabla"
    # La descargada entra una sola vez, por la bandeja: su URL de origen ya no
    # está, porque de ese archivo responde ahora el cruce con la API.
    assert "https://example.com/1" not in urls
    assert len(urls) == len(set(urls)), "hay filas repetidas"


def test_a_running_batch_keeps_its_own_settings() -> None:
    """Los ajustes del lote en marcha describen lo que se está bajando ahora.

    Pisarlos con los de la pantalla de pegar dejaba a `_remember` y al resumen
    mirando una carpeta distinta de la que estaba recibiendo el audio.
    """
    window = _window_mid_batch()
    en_marcha = window.paste_view.settings()
    window.settings = en_marcha
    window.paste_view.folder = Path("D:/otra-carpeta-cualquiera")

    window._on_inbox_loaded(_catalog(), _bandeja(), "")

    assert window.settings is en_marcha, "se cambió la carpeta a media tanda"


def test_showing_the_library_does_not_measure_the_folder() -> None:
    """Ver la biblioteca es una petición, no un ffprobe por archivo.

    La bandeja es otra pregunta y cuesta medir la carpeta entera; traerla para
    pintar una tabla que no la usa se pagaba en cada clic.
    """
    window = MainWindow()
    lanzado = {}
    window._load_library = lambda **kw: lanzado.update(kw)

    window._show_library()

    assert lanzado.get("then") == LIBRARY
    assert lanzado.get("with_inbox") is False


def test_the_two_kinds_of_waiting_are_told_apart() -> None:
    """«En espera» eran dos problemas distintos en el mismo montón.

    A una le falta el año de un disco que existe y se arregla desde la ventana;
    a la otra le falta el disco entero, y fecharle el single inventado la
    publicaría dentro de un álbum basura con el nombre de la canción.
    """
    from pulse_dl.catalog import CatalogTrack

    suelta = CatalogTrack(slug="bob-marley-caution", title="Caution - Original",
                          artist="Bob Marley", album="Caution - Original", year=None,
                          has_cover=False, album_slug="single-bob-marley-caution",
                          is_published=False)
    con_disco = CatalogTrack(slug="bob-marley-hammer", title="Hammer",
                             artist="Bob Marley", album="Reggae", year=None,
                             has_cover=False, album_slug="bob-marley-reggae",
                             is_published=False)

    assert suelta.sin_disco and suelta.espera_por == "sin disco"
    assert not con_disco.sin_disco and con_disco.espera_por == "falta año"
    # Una publicada no espera nada, tenga el slug que tenga.
    assert CatalogTrack(slug="s", title="t", artist="a", album="al", year=2019,
                        has_cover=True).espera_por is None


def test_the_library_can_filter_each_kind() -> None:
    """Poder verlas por separado es lo que decide qué arreglo toca."""
    from ui.library_view import EN_ESPERA, FALTA_AÑO, SIN_DISCO, TODAS

    window = MainWindow()
    window.library_view.set_tracks([
        _catalog_track(slug="a", title="Caution", album="Caution",
                       album_slug="single-a", is_published=False),
        _catalog_track(slug="b", title="Hammer", album_slug="bob-marley-reggae",
                       is_published=False),
        _catalog_track(slug="c", title="Adore You", album_slug="fine-line"),
    ])
    vista = window.library_view

    vista.estado_box.setCurrentText(TODAS)
    assert len(vista._visibles()) == 3
    vista.estado_box.setCurrentText(EN_ESPERA)
    assert len(vista._visibles()) == 2
    vista.estado_box.setCurrentText(SIN_DISCO)
    assert [p.title for p in vista._visibles()] == ["Caution"]
    vista.estado_box.setCurrentText(FALTA_AÑO)
    assert [p.title for p in vista._visibles()] == ["Hammer"]


def test_the_year_button_is_offered_only_where_it_helps() -> None:
    """Sobre una suelta el botón «funcionaría», y eso es peor que no hacer nada."""
    window = MainWindow()
    vista = window.library_view
    vista.set_tracks([
        _catalog_track(slug="b", title="Hammer", album_slug="bob-marley-reggae",
                       is_published=False),
        _catalog_track(slug="a", title="Caution", album="Caution",
                       album_slug="single-a", is_published=False),
    ])

    vista.tabla.selectRow(0)
    assert vista.year_button.isEnabled(), "no se ofreció donde sí arregla"
    vista.tabla.selectRow(1)
    assert not vista.year_button.isEnabled(), "se ofreció sobre una pista sin disco"
    assert "rescatar" in vista.year_button.toolTip()


ALBUMES = [
    {"id": "al1", "slug": "bob-marley-and-the-wailers-kaya", "title": "Kaya",
     "artistName": "Bob Marley and the Wailers", "year": 1978},
    {"id": "al2", "slug": "bob-marley-and-the-wailers-reggae", "title": "Reggae",
     "artistName": "Bob Marley and the Wailers", "year": 0},
    {"id": "al3", "slug": "otro-disco", "title": "The Black Parade",
     "artistName": "My Chemical Romance", "year": 2006},
]


def test_a_loose_track_can_be_given_an_album() -> None:
    """Era lo único que no se podía arreglar desde la ventana."""
    window = MainWindow()
    vista = window.library_view
    vista.set_tracks(
        [_catalog_track(slug="a", title="Caution", album="Caution",
                       album_slug="single-a", is_published=False)],
        ALBUMES,
    )
    vista.tabla.selectRow(0)

    assert vista.disco_button.isEnabled(), "no se ofreció mover de disco a una suelta"


def test_moving_is_not_offered_over_published_tracks() -> None:
    """Reorganizar el catálogo publicado no debe caer de un clic de más."""
    window = MainWindow()
    vista = window.library_view
    vista.set_tracks([_catalog_track(slug="c", title="Adore You")], ALBUMES)
    vista.tabla.selectRow(0)

    assert not vista.disco_button.isEnabled()


def test_the_artists_own_albums_come_first() -> None:
    """Y «suyos» se decide por inclusión, porque el artista puede estar partido.

    «Bob Marley» y «Bob Marley and the Wailers» son dos fichas del mismo señor:
    exigir coincidencia exacta escondería justo el disco que se está buscando.
    """
    window = MainWindow()
    vista = window.library_view
    vista.set_tracks([], ALBUMES)

    suelta = _catalog_track(slug="a", title="Is This Love (Montmartre Remix)",
                            artist="Bob Marley", album_slug="single-a", is_published=False)
    etiquetas = [e for e, _ in vista._discos_para(suelta)]

    assert etiquetas[0] == "Kaya · 1978", etiquetas
    assert etiquetas[1] == "Reggae · sin año", etiquetas
    assert etiquetas[2].startswith("My Chemical Romance —"), etiquetas


def test_changing_the_filter_does_not_leave_a_stale_selection() -> None:
    """El panel describía una pista que el filtro ya no enseñaba.

    Con los botones activos según esa pista fantasma se podía pulsar un arreglo
    creyéndolo sobre otra cosa.
    """
    from ui.library_view import SIN_DISCO

    window = MainWindow()
    vista = window.library_view
    vista.set_tracks([
        _catalog_track(slug="b", title="Hammer", album="Reggae",
                       album_slug="bob-marley-reggae", is_published=False),
        _catalog_track(slug="a", title="Caution", album="Caution",
                       album_slug="single-a", is_published=False),
    ], ALBUMES)

    vista.tabla.selectRow(0)                      # Hammer, «falta año»
    assert vista.year_button.isEnabled()

    vista.estado_box.setCurrentText(SIN_DISCO)    # Hammer deja de verse
    assert not vista.year_button.isEnabled(), "el botón siguió activo por una fila oculta"


def test_the_shelf_button_appears_when_there_are_loose_tracks() -> None:
    """El arreglo de las sueltas tiene que estar en la ventana, no en la terminal."""
    window = MainWindow()
    vista = window.library_view

    vista.set_tracks([_catalog_track(slug="c", title="Adore You")], ALBUMES)
    assert not vista.shelf_button.isEnabled(), "se ofreció sin nada que agrupar"

    vista.set_tracks([
        _catalog_track(slug="a", title="Caution", album="Caution",
                       album_slug="single-a", is_published=False),
        _catalog_track(slug="b", title="Mr. Brown", album="Mr. Brown",
                       album_slug="single-b", is_published=False),
    ], ALBUMES)
    assert vista.shelf_button.isEnabled()
    assert "(2)" in vista.shelf_button.text(), vista.shelf_button.text()


def test_the_shelf_shows_what_it_will_do_before_touching_anything() -> None:
    """Cambia datos publicados: enseñarlo antes no es un lujo.

    Se comprueba que el primer viaje no escribe: al planear no puede salir
    ninguna petición, y sin confirmar tampoco.
    """
    from PySide6.QtWidgets import QMessageBox

    window = MainWindow()
    enviados: list = []
    original_patch = rescatar._patch
    original_exec = QMessageBox.exec
    rescatar._patch = lambda *a, **k: enviados.append(a) or {}
    QMessageBox.exec = lambda self: QMessageBox.No      # el usuario dice que no
    try:
        grupo = rescatar.Group(
            artist_id="a1", artist_name="Bob Marley", album_title=rescatar.INEDITOS,
            year=1977, tracks=[{"id": "t1", "title": "Caution", "albumId": "s1"}],
            target_id="s1", target_title="Caution", cover_url="http://x/foto.jpg",
        )
        window._on_shelved([grupo], None, "")
    finally:
        rescatar._patch = original_patch
        QMessageBox.exec = original_exec

    assert not enviados, "escribió sin que se confirmara"


def _catalog_track(**kw):
    from pulse_dl.catalog import CatalogTrack

    # Sin carátula salvo que la prueba la pida: ninguna suite toca la red, y una
    # URL de mentira lanzaría una descarga de verdad contra un host inexistente.
    base = dict(slug="s", title="Adore You", artist="Harry Styles", album="Fine Line",
                year=2019, has_cover=True, cover_url=None,
                stream_url="http://x/s.mp3", duration=207, album_id="al1",
                is_published=True)
    base.update(kw)
    return CatalogTrack(**base)


def test_the_catalog_panel_shows_the_selected_track() -> None:
    """La lista dice qué hay; el panel dice qué es."""
    window = MainWindow()
    window.library_view.set_tracks([_catalog_track()])
    window.library_view.tabla.selectRow(0)

    panel = window.library_view.detalle
    assert panel.title.text() == "Adore You"
    assert panel.fields["Álbum"].text() == "Fine Line"
    assert panel.fields["Año"].text() == "2019"
    assert panel.fields["Estado"].text() == "publicada"
    assert panel.aviso.text() == ""


def test_a_waiting_track_says_what_is_missing() -> None:
    window = MainWindow()
    window.library_view.set_tracks([_catalog_track(is_published=False, year=None)])
    window.library_view.tabla.selectRow(0)

    panel = window.library_view.detalle
    # El estado dice además por qué espera: sin eso hay que abrir cada fila para
    # averiguar cuál de los dos arreglos le toca.
    assert panel.fields["Estado"].text() == "en espera · falta año"
    assert "falta el año" in panel.aviso.text()
    assert panel.fields["Año"].text().startswith("—")


def test_seeing_the_album_filters_and_clears_the_state() -> None:
    """Pedir un disco y que salga a medias por un filtro puesto sería absurdo."""
    window = MainWindow()
    vista = window.library_view
    vista.set_tracks([
        _catalog_track(slug="a", title="Adore You"),
        _catalog_track(slug="b", title="Golden", is_published=False),
        _catalog_track(slug="c", title="As It Was", album="Harry's House", year=2022),
    ])
    # Se llega aquí mirando lo que quedó en espera, que es el uso típico.
    vista.estado_box.setCurrentText("En espera")
    assert len(vista._visibles()) == 1
    vista.tabla.selectRow(0)

    vista.album_button.click()

    assert vista.buscar.text() == "Fine Line"
    assert vista.estado_box.currentText() == "Todas"
    assert len(vista._visibles()) == 2, "no salió el disco entero"

    vista.clear_button.click()
    assert len(vista._visibles()) == 3


def test_a_cover_arriving_late_does_not_paint_over_another_track() -> None:
    """La red no respeta el orden en que se pulsa.

    Recorrer la lista con el teclado lanza una descarga por fila. Si la de la
    primera llega cuando ya vas por la cuarta, pintarla pondría la carátula de
    un disco sobre la ficha de otro.
    """
    from ui.catalog_detail import CatalogDetail

    panel = CatalogDetail()
    panel._pool = type("Pool", (), {"start": lambda self, t: None})()
    panel.show_track(_catalog_track(cover_url="http://x/primera.jpg"))
    panel.show_track(_catalog_track(cover_url="http://x/segunda.jpg"))

    panel._llego("http://x/primera.jpg", b"")
    assert panel._esperando == "http://x/segunda.jpg"
    # La tardía se guarda en caché, pero no se pinta.
    assert "http://x/primera.jpg" in panel._cache


def test_a_cover_is_downloaded_once_per_url() -> None:
    """Las pistas de un disco comparten carátula: la segunda sale de la caché."""
    from ui.catalog_detail import CatalogDetail

    panel = CatalogDetail()
    lanzadas = []
    panel._pool = type("Pool", (), {"start": lambda self, t: lanzadas.append(t.url)})()

    panel.show_track(_catalog_track(slug="a", cover_url="http://x/fine-line.jpg"))
    assert lanzadas == ["http://x/fine-line.jpg"]

    panel._llego("http://x/fine-line.jpg", b"")
    panel.show_track(_catalog_track(slug="b", cover_url="http://x/fine-line.jpg"))
    assert lanzadas == ["http://x/fine-line.jpg"], "se volvió a bajar la misma carátula"


def test_a_track_without_a_cover_asks_for_nothing() -> None:
    from ui.catalog_detail import CatalogDetail

    panel = CatalogDetail()
    lanzadas = []
    panel._pool = type("Pool", (), {"start": lambda self, t: lanzadas.append(t.url)})()

    panel.show_track(_catalog_track(cover_url=None))
    assert not lanzadas
    assert panel.cover.text() == "sin carátula"


def test_the_summary_bar_counts_what_can_be_published() -> None:
    """Sin esto había que leer un número perdido entre los botones del pie."""
    window = _window_with_rows()
    window._refresh_status()
    resumen = window.review_view.summary

    # La única con ficha no tiene el archivo en disco, así que no entraría.
    assert resumen.total.value.text() == "1"
    assert resumen.blocked.value.text() == "1"
    assert "sin catálogo" in resumen.catalog.text()


def test_running_something_blocks_the_buttons_that_would_collide() -> None:
    """Pulsar «Sincronizar» dos veces seguidas dejaría dos hilos escribiendo."""
    review = _window_with_rows().review_view

    review.busy(True)
    assert not review.lookup_button.isEnabled()
    assert not review.send_button.isEnabled()

    review.busy(False)
    assert review.lookup_button.isEnabled()
    assert review.send_button.isEnabled()
    # Detener nunca se bloquea: es la salida de emergencia.
    assert review.cancel_button.isEnabled()


def test_missing_album_and_year_are_flagged() -> None:
    window = _window_with_rows()
    model = window.model
    assert model.data(model.index(0, COL_WARN)) == "⚠"
    assert model.pending_review() == 1


def test_editing_the_table_updates_the_record_and_clears_the_flag() -> None:
    window = _window_with_rows()
    model = window.model
    assert model.setData(model.index(0, COL_ALBUM), "OK Computer", Qt.EditRole)
    assert model.setData(model.index(0, COL_YEAR), "1997", Qt.EditRole)

    record = model.items[0].record
    assert record.album == "OK Computer"
    assert record.year == 1997
    assert not record.needs_review, "corregir a mano debe retirar el aviso"
    assert model.pending_review() == 0


def test_invalid_year_is_rejected() -> None:
    model = _window_with_rows().model
    assert not model.setData(model.index(0, COL_YEAR), "mil novecientos", Qt.EditRole)
    assert not model.setData(model.index(0, COL_YEAR), "1200", Qt.EditRole)
    assert model.items[0].record.year is None


def test_rows_without_record_are_not_editable() -> None:
    model = _window_with_rows().model
    flags = model.flags(model.index(1, COL_ARTIST))
    assert not (flags & Qt.ItemIsEditable)


def test_unchecking_excludes_from_export() -> None:
    window = _window_with_rows()
    model = window.model
    model.setData(model.index(0, COL_CHECK), Qt.Unchecked.value, Qt.CheckStateRole)
    assert model.items[0].record.selected is False
    assert model.pending_review() == 0


def test_paste_view_produces_usable_settings() -> None:
    """Regresión del AttributeError: el combo debe dar un enum, no una cadena."""
    from pulse_dl.config import AudioFormat, OnDuplicate
    from pulse_dl.download import _postprocessors

    window = MainWindow()
    for index in range(window.paste_view.format_box.count()):
        window.paste_view.format_box.setCurrentIndex(index)
        settings = window.paste_view.settings()
        assert isinstance(settings.audio_format, AudioFormat), settings.audio_format
        assert isinstance(settings.on_duplicate, OnDuplicate)
        # Esta llamada era la que lanzaba AttributeError.
        _postprocessors(settings)


def test_detail_panel_shows_the_selected_track() -> None:
    window = _window_with_rows()
    window.review_view.table.selectRow(0)
    detalle = window.review_view.detail

    assert detalle.title.text() == "No Surprises"
    assert detalle.subtitle.text() == "Radiohead"
    assert detalle.fields["Duración"].text() == "3:47"
    assert "192 kbps" in detalle.fields["Calidad"].text()
    assert detalle.fields["Álbum"].text().startswith("—"), "debe señalar lo que falta"


def test_detail_panel_compares_output_with_source() -> None:
    """Saber que 192 salió de 130 es lo que dice si convertir sirvió de algo."""
    window = _window_with_rows()
    window.model.items[0].record.source_bitrate = 130
    window.review_view.table.selectRow(0)
    assert "origen 130" in window.review_view.detail.fields["Calidad"].text()


def test_detail_panel_empties_when_the_row_has_no_record() -> None:
    window = _window_with_rows()
    window.review_view.table.selectRow(1)  # fila aún descargando
    assert window.review_view.detail.title.text() == "—"
    assert not window.review_view.detail.open_button.isEnabled()


def test_detail_panel_updates_after_editing_the_table() -> None:
    window = _window_with_rows()
    window.review_view.table.selectRow(0)
    model = window.model
    model.setData(model.index(0, COL_ALBUM), "OK Computer", Qt.EditRole)
    assert window.review_view.detail.fields["Álbum"].text() == "OK Computer"


def test_file_path_survives_the_event_round_trip() -> None:
    """Sin la ruta, el panel no puede mostrar portada ni abrir la carpeta."""
    from pulse_dl.models import TrackRecord

    original = TrackRecord(url="u", title="T", artist="A",
                           file_path=Path("C:/musica/a.mp3"), file_name="a.mp3")
    payload = original.to_dict()
    assert payload["filePath"] == str(Path("C:/musica/a.mp3"))


def _run() -> int:
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        try:
            fn()
        except AssertionError as error:
            failures += 1
            print(f"FALLA  {name}\n       {error}")
        except Exception as error:  # noqa: BLE001
            failures += 1
            print(f"ERROR  {name}\n       {type(error).__name__}: {error}")
        else:
            print(f"ok     {name}")
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())


def test_the_tabs_split_the_queue_by_stage() -> None:
    """Una tanda larga mezcla lo que baja, lo que ya está y lo que reventó."""
    from pulse_dl.events import Stage
    from ui import filters

    window = _window_with_rows()
    items = window.model.items
    items[0].stage = Stage.DOWNLOADING.value
    items[1].stage = Stage.FAILED.value
    review = window.review_view

    review._set_grupo(filters.DESCARGANDO)
    assert review.proxy.rowCount() == 1

    review._set_grupo(filters.PROBLEMAS)
    assert review.proxy.rowCount() == 1

    review._set_grupo(filters.TODAS)
    assert review.proxy.rowCount() == 2


def test_the_text_filter_looks_at_title_artist_and_album() -> None:
    window = _window_with_rows()
    review = window.review_view

    review._on_buscar("radiohead")
    assert review.proxy.rowCount() == 1, "solo la fila con ficha lleva artista"

    review._on_buscar("no existe esto")
    assert review.proxy.rowCount() == 0

    review._on_buscar("")
    assert review.proxy.rowCount() == 2


def test_a_filtered_row_still_maps_to_the_right_record() -> None:
    """El fallo que enseñaría el detalle de otra pista con un filtro puesto."""
    window = _window_with_rows()
    review = window.review_view
    esperado = next(i.record for i in window.model.items if i.record)

    review._on_buscar("radiohead")
    review.table.selectRow(0)
    assert review.selected_records() == [esperado]


def test_a_playlist_row_becomes_one_row_per_song() -> None:
    """El fallo que dejaba la lista clavada en «esperando».

    El motor solo sabe de una lista cuando ya la ha resuelto, así que la fila se
    crea con la URL de la lista. Si no se sustituye, los avisos de progreso
    llegan con URLs que la cola no conoce, se descartan en silencio y no se
    mueve nada nunca.
    """
    from pulse_dl.events import Event

    window = MainWindow()
    lista = "https://music.youtube.com/playlist?list=OLAK5uy_x"
    window.model.reset_items([QueueItem(index=1, url=lista)])
    window._index_by_url = {lista: 0}

    canciones = [f"https://music.youtube.com/watch?v=id{n}" for n in range(3)]
    window._on_event(Event(kind="expandida", url=lista,
                           message="la lista contiene 3 elementos",
                           payload={"urls": canciones}))

    assert len(window.model.items) == 3, "una fila por canción, no una por lista"
    assert [i.url for i in window.model.items] == canciones
    # Lo que de verdad estaba roto: que el progreso encuentre su fila.
    assert all(u in window._index_by_url for u in canciones)
    assert lista not in window._index_by_url


def test_expanding_a_playlist_keeps_the_rest_of_the_queue() -> None:
    """Encolar en varias tandas debe seguir leyéndose en orden."""
    from pulse_dl.events import Event

    window = MainWindow()
    lista = "https://music.youtube.com/playlist?list=OLAK5uy_x"
    otra = "https://example.com/otra"
    window.model.reset_items([
        QueueItem(index=1, url=otra),
        QueueItem(index=2, url=lista),
    ])
    window._index_by_url = {otra: 0, lista: 1}

    canciones = ["https://music.youtube.com/watch?v=a", "https://music.youtube.com/watch?v=b"]
    window._on_event(Event(kind="expandida", url=lista, payload={"urls": canciones}))

    assert [i.url for i in window.model.items] == [otra, *canciones]
    assert [i.index for i in window.model.items] == [1, 2, 3], "el orden se renumera"
