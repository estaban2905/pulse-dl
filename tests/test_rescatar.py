"""Rescate de las pistas que subieron sin álbum. Sin red: el cliente es falso."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl import rescatar
from pulse_dl.musicbrainz import Match

ARTISTA = "11111111-1111-1111-1111-111111111111"
ALBUM_REAL = "22222222-2222-2222-2222-222222222222"
SINGLE_A = "33333333-3333-3333-3333-333333333333"
SINGLE_B = "44444444-4444-4444-4444-444444444444"


def _payload() -> dict:
    return {
        "tracks": [
            {"id": "t1", "slug": "harry-styles-watermelon-sugar", "title": "Watermelon Sugar",
             "artistId": ARTISTA, "artistName": "Harry Styles", "albumId": SINGLE_A,
             "isPublished": False},
            {"id": "t2", "slug": "harry-styles-treat-people", "title": "Treat People With Kindness",
             "artistId": ARTISTA, "artistName": "Harry Styles", "albumId": SINGLE_B,
             "isPublished": False},
            {"id": "t3", "slug": "harry-styles-adore-you", "title": "Adore You",
             "artistId": ARTISTA, "artistName": "Harry Styles", "albumId": ALBUM_REAL,
             "isPublished": True},
        ],
        "albums": [
            {"id": ALBUM_REAL, "slug": "harry-styles-fine-line", "title": "Fine Line",
             "artistId": ARTISTA, "artistName": "Harry Styles", "year": 2019},
            {"id": SINGLE_A, "slug": "single-harry-styles-watermelon-sugar",
             "title": "Watermelon Sugar", "artistId": ARTISTA, "artistName": "Harry Styles",
             "year": 0},
            {"id": SINGLE_B, "slug": "single-harry-styles-treat-people",
             "title": "Treat People With Kindness", "artistId": ARTISTA,
             "artistName": "Harry Styles", "year": 0},
        ],
    }


class FakeClient:
    """Responde lo que MusicBrainz habría respondido, sin salir a la red."""

    def __init__(self, respuestas: dict[str, Match | None]) -> None:
        self.respuestas = respuestas
        self.consultas: list[tuple[str, str]] = []

    def search(self, artist, title):
        self.consultas.append((artist, title))
        return self.respuestas.get(title)


FINE_LINE = Match(artist="Harry Styles", title="—", album="Fine Line", year=2019,
                  release_id="r-1", release_group_id="rg-1", score=100)


def test_only_waiting_tracks_are_touched() -> None:
    """Una pista publicada no entra en el plan aunque comparta álbum."""
    cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                          "Treat People With Kindness": FINE_LINE})
    grupos, sin_resolver = rescatar.plan(_payload(), client=cliente)

    assert not sin_resolver
    assert [t for (_, t) in cliente.consultas] == [
        "Watermelon Sugar", "Treat People With Kindness"
    ], "se consultó por una pista ya publicada"
    assert len(grupos) == 1
    assert {t["id"] for t in grupos[0].tracks} == {"t1", "t2"}


def test_an_existing_album_is_preferred_over_renaming_a_single() -> None:
    """Fine Line ya existe: las pistas van ahí y no se reconvierte nada."""
    cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                          "Treat People With Kindness": FINE_LINE})
    grupos, _ = rescatar.plan(_payload(), client=cliente)

    grupo = grupos[0]
    assert grupo.target_id == ALBUM_REAL
    assert grupo.target_existed is True
    assert grupo.year == 2019


def test_without_a_real_album_a_synthetic_single_is_reused() -> None:
    """Sin disco donde meterlas, se renombra uno de los singles fabricados."""
    payload = _payload()
    payload["albums"] = [a for a in payload["albums"] if a["id"] != ALBUM_REAL]
    payload["tracks"] = [t for t in payload["tracks"] if t["id"] != "t3"]

    cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                          "Treat People With Kindness": FINE_LINE})
    grupos, _ = rescatar.plan(payload, client=cliente)

    grupo = grupos[0]
    assert grupo.target_id in (SINGLE_A, SINGLE_B)
    assert grupo.target_existed is False
    assert grupo.album_title == "Fine Line"


def test_a_synthetic_single_is_told_apart_by_its_slug() -> None:
    """Un disco homónimo de su tema no debe confundirse con un single fabricado."""
    albums = {a["id"]: a for a in _payload()["albums"]}
    sintetica = {"slug": "harry-styles-watermelon-sugar",
                 "title": "Watermelon Sugar", "albumId": SINGLE_A}
    assert rescatar.is_synthetic(sintetica, albums)

    # Mismo título, pero el álbum tiene slug propio: es un disco de verdad.
    legitima = {"slug": "harry-styles-adore-you", "title": "Adore You",
                "albumId": ALBUM_REAL}
    assert not rescatar.is_synthetic(legitima, albums)


def test_a_track_without_a_match_is_left_alone() -> None:
    cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                          "Treat People With Kindness": None})
    grupos, sin_resolver = rescatar.plan(_payload(), client=cliente)

    assert len(sin_resolver) == 1
    assert "Treat People" in sin_resolver[0][0]
    assert sum(len(g.tracks) for g in grupos) == 1


def test_the_dry_run_sends_nothing() -> None:
    enviados: list = []
    original = rescatar._patch
    rescatar._patch = lambda *a, **k: enviados.append(a) or {}
    try:
        cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                              "Treat People With Kindness": FINE_LINE})
        grupos, _ = rescatar.plan(_payload(), client=cliente)
        informe = rescatar.apply(grupos, token="x", dry_run=True)
    finally:
        rescatar._patch = original

    assert not enviados, "el dry-run mandó peticiones"
    assert len(informe.published) == 2


def test_the_move_happens_before_the_year() -> None:
    """El PATCH del álbum publica lo que ya esté dentro: mover primero o nada.

    Si se fechara el álbum antes de mover las pistas, `updateAlbum` publicaría
    solo lo que ya estaba en él y las movidas después se quedarían esperando.
    """
    llamadas: list[str] = []

    def fake_patch(url, body, *, token, timeout=30):
        llamadas.append(url)
        return {"published": 2}

    original = rescatar._patch
    rescatar._patch = fake_patch
    try:
        cliente = FakeClient({"Watermelon Sugar": FINE_LINE,
                              "Treat People With Kindness": FINE_LINE})
        grupos, _ = rescatar.plan(_payload(), client=cliente)
        informe = rescatar.apply(grupos, token="x")
    finally:
        rescatar._patch = original

    assert len(llamadas) == 3, llamadas
    assert all("/tracks/" in u for u in llamadas[:2]), llamadas
    assert "/albums/" in llamadas[-1], llamadas
    assert informe.moved == 2
    assert len(informe.published) == 2


def test_an_album_that_only_needs_the_year_is_not_renamed() -> None:
    """Si el título ya es el correcto, el PATCH lleva solo el año."""
    payload = _payload()
    for album in payload["albums"]:
        if album["id"] == ALBUM_REAL:
            album["year"] = 0
    payload["tracks"][2]["isPublished"] = False

    cuerpos: list[dict] = []

    def fake_patch(url, body, *, token, timeout=30):
        cuerpos.append(body)
        return {"published": 1}

    original = rescatar._patch
    rescatar._patch = fake_patch
    try:
        cliente = FakeClient({"Adore You": FINE_LINE})
        grupos, _ = rescatar.plan(
            {"tracks": [payload["tracks"][2]], "albums": payload["albums"]}, client=cliente
        )
        rescatar.apply(grupos, token="x")
    finally:
        rescatar._patch = original

    assert cuerpos == [{"year": 2019}], cuerpos


def test_the_year_is_read_from_the_title() -> None:
    """Las rarezas suelen llevar la fecha escrita; es la única que hay."""
    assert rescatar.year_from_title(
        "Crazy Baldhead Running Away (Live At The Rainbow Theatre, London 1977)") == 1977
    assert rescatar.year_from_title("Talkin' Blues (Alternate Version)") is None
    # El más antiguo: grabación y reedición pueden citarse juntas.
    assert rescatar.year_from_title("Natty Dread Demo 1974 (reedición 2002)") == 1974
    # Un número de cuatro cifras que no es un año no debe colarse.
    assert rescatar.year_from_title("Track 12345") is None


def test_unresolvable_tracks_go_to_the_artists_shelf() -> None:
    """Lo que MusicBrainz no reconocerá nunca deja de quedarse en espera."""
    cliente = FakeClient({"Watermelon Sugar": None, "Treat People With Kindness": None})
    grupos, sin_resolver = rescatar.plan(_payload(), client=cliente, agrupar_sueltas=True)

    assert len(grupos) == 1, grupos
    grupo = grupos[0]
    assert grupo.album_title == rescatar.INEDITOS
    assert {t["id"] for t in grupo.tracks} == {"t1", "t2"}, "no se agruparon las dos"
    assert grupo.target_id in (SINGLE_A, SINGLE_B)
    assert not sin_resolver, sin_resolver


def test_a_track_in_a_real_album_is_never_moved_to_the_shelf() -> None:
    """Sacarla de su disco real para meterla en un cajón rompería un dato bueno.

    A «Adore You» solo le falta el año de «Fine Line». Su arreglo es fechar ese
    disco, no mudarla a otro sitio.
    """
    payload = _payload()
    payload["tracks"][2]["isPublished"] = False       # Adore You, en Fine Line

    cliente = FakeClient({})                          # nada se reconoce
    grupos, sin_resolver = rescatar.plan(payload, client=cliente, agrupar_sueltas=True)

    agrupadas = {t["id"] for g in grupos for t in g.tracks}
    assert "t3" not in agrupadas, "movió una pista que ya tenía disco de verdad"
    motivos = {etiqueta: motivo for etiqueta, motivo in sin_resolver}
    assert any("Adore You" in e for e in motivos), sin_resolver
    # Y se cuenta una sola vez, no dos con motivos distintos.
    assert len(sin_resolver) == len({e for e, _ in sin_resolver})


def test_a_network_failure_is_not_treated_as_unresolvable() -> None:
    """No haber podido preguntar no es lo mismo que no tener disco."""
    from pulse_dl.musicbrainz import LookupUnavailable

    class Caida:
        def search(self, artist, title):
            raise LookupUnavailable("la red no responde")

    grupos, sin_resolver = rescatar.plan(_payload(), client=Caida(), agrupar_sueltas=True)

    assert not grupos, "agrupó pistas sobre las que no se sabe nada"
    assert len(sin_resolver) == 2


def test_the_shelf_wears_the_artists_photo() -> None:
    """El cajón se viste con el retrato del artista, que es lo que se pidió."""
    payload = _payload()
    payload["artists"] = [
        {"id": ARTISTA, "slug": "harry-styles", "name": "Harry Styles",
         "photoUrl": "http://x/media/covers/retrato.jpg"},
    ]
    cliente = FakeClient({"Watermelon Sugar": None, "Treat People With Kindness": None})
    grupos, _ = rescatar.plan(payload, client=cliente, agrupar_sueltas=True)

    assert grupos[0].cover_url == "http://x/media/covers/retrato.jpg"


def test_without_a_photo_it_borrows_an_album_cover() -> None:
    """Sin retrato, la carátula de uno de sus discos antes que el relleno gris.

    Evita salir a buscar la imagen a un servicio nuevo —MusicBrainz no sirve
    retratos— y deja el cajón pareciéndose al resto de la obra del artista.
    """
    payload = _payload()
    payload["artists"] = [
        {"id": ARTISTA, "slug": "harry-styles", "name": "Harry Styles", "photoUrl": None},
    ]
    for album in payload["albums"]:
        album["coverUrl"] = ("http://x/media/covers/fine-line.jpg"
                             if album["id"] == ALBUM_REAL
                             else "http://x/media/covers/placeholder.png")

    cliente = FakeClient({"Watermelon Sugar": None, "Treat People With Kindness": None})
    grupos, _ = rescatar.plan(payload, client=cliente, agrupar_sueltas=True)

    assert grupos[0].cover_url == "http://x/media/covers/fine-line.jpg"


def test_a_curated_cover_is_never_overwritten() -> None:
    """Vestir un cajón no puede pisar la portada de un disco que ya existía."""
    cuerpos: list[dict] = []

    def fake_patch(url, body, *, token, timeout=30):
        cuerpos.append(body)
        return {"published": 2}

    grupo = rescatar.Group(
        artist_id=ARTISTA, artist_name="Harry Styles", album_title="Fine Line",
        year=2019, tracks=[{"id": "t1", "title": "Watermelon Sugar", "albumId": ALBUM_REAL}],
        target_id=ALBUM_REAL, target_title="Fine Line", target_existed=True,
        cover_url="http://x/media/covers/otra.jpg",
    )

    original = rescatar._patch
    rescatar._patch = fake_patch
    try:
        rescatar.apply([grupo], token="x")
    finally:
        rescatar._patch = original

    assert cuerpos == [{"year": 2019}], cuerpos


def test_already_published_loose_tracks_are_found_too() -> None:
    """Las que se subieron antes del estante entraron al catálogo igual de sueltas.

    Están publicadas, así que «en espera» no las enseña y nada las señalaba,
    pero siguen dentro de un álbum falso de una sola canción.
    """
    payload = _payload()
    payload["tracks"][0]["isPublished"] = True          # Watermelon Sugar, ya dentro

    assert [t["id"] for t in rescatar.sueltas(payload)] == ["t2"]
    con_viejas = rescatar.sueltas(payload, incluir_publicadas=True)
    assert {t["id"] for t in con_viejas} == {"t1", "t2"}


def test_an_existing_shelf_is_reused_not_duplicated() -> None:
    """Montar otro dejaría dos «Inéditos» del mismo artista."""
    payload = _payload()
    # El estante conserva el slug con el que nació: renombrar no lo cambia.
    for album in payload["albums"]:
        if album["id"] == SINGLE_A:
            album["title"] = rescatar.INEDITOS
            album["year"] = 1977

    grupos, _ = rescatar.ineditos(payload, rescatar.sueltas(payload, incluir_publicadas=True))

    assert len(grupos) == 1, grupos
    grupo = grupos[0]
    assert grupo.target_id == SINGLE_A, "no reutilizó el estante que ya existía"
    assert grupo.target_existed is True
    assert grupo.year == 1977, "cambió el año del estante por una recién llegada"
    # La que cedió su álbum para crear el estante ya no es una suelta.
    assert {t["id"] for t in grupo.tracks} == {"t2"}


def test_a_shelved_track_is_no_longer_loose() -> None:
    """Si no, cada pasada montaría un «Inéditos» encima del anterior."""
    albums = {a["id"]: a for a in _payload()["albums"]}
    albums[SINGLE_A]["title"] = rescatar.INEDITOS

    ya_guardada = {"slug": "harry-styles-watermelon-sugar", "albumId": SINGLE_A}
    assert not rescatar.is_synthetic(ya_guardada, albums)


def test_a_renamed_single_is_a_real_album_now() -> None:
    """El slug dice cómo nació el álbum, no cómo está hoy.

    Caso real del catálogo: «As It Was» vive en un álbum titulado «Harry's
    House» con año 2022, pero cuyo slug sigue siendo `single-harry-styles-as-it-
    was` porque renombrar nunca cambia el slug. Fiarse solo del slug la habría
    sacado de su disco correcto para meterla en el cajón de rarezas.
    """
    albums = {a["id"]: a for a in _payload()["albums"]}
    albums[SINGLE_A]["title"] = "Harry's House"
    albums[SINGLE_A]["year"] = 2022

    ya_arreglada = {"slug": "harry-styles-watermelon-sugar",
                    "title": "Watermelon Sugar", "albumId": SINGLE_A}
    assert not rescatar.is_synthetic(ya_arreglada, albums)


def test_a_homonymous_album_is_still_told_apart() -> None:
    """Y el título solo tampoco basta: hay discos que se llaman como su tema."""
    albums = {a["id"]: a for a in _payload()["albums"]}
    # Álbum de verdad, con slug propio, homónimo de su canción principal.
    homonimo = {"slug": "harry-styles-adore-you", "title": "Adore You",
                "albumId": ALBUM_REAL}
    albums[ALBUM_REAL]["title"] = "Adore You"
    assert not rescatar.is_synthetic(homonimo, albums)


def test_grouping_is_off_unless_asked() -> None:
    """El comportamiento de siempre no cambia sin pedirlo."""
    cliente = FakeClient({"Watermelon Sugar": None, "Treat People With Kindness": None})
    grupos, sin_resolver = rescatar.plan(_payload(), client=cliente)

    assert not grupos
    assert len(sin_resolver) == 2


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
