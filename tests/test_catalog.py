"""Lectura del catálogo publicado y canonización de fichas. Sin red."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.catalog import Catalog, canonicalise
from pulse_dl.download import AlreadyPublished
from pulse_dl.enrich import enrich, needs_lookup
from pulse_dl import publish
from pulse_dl.models import TrackRecord
from test_enrich import MATCH, FakeClient

# Recorte del catálogo real, con los casos que de verdad aparecieron: un
# artista escrito en mayúsculas, un álbum acentuado y un archivo cuyo nombre
# venía al revés.
PAYLOAD = {
    "artists": [
        {"id": "a1", "slug": "miranda", "name": "Miranda!",
         "genres": ["Pop"], "photoUrl": "/media/covers/x.jpg"},
        {"id": "a2", "slug": "radiohead", "name": "Radiohead",
         "genres": [], "photoUrl": "/media/covers/y.jpg"},
    ],
    "albums": [
        {"id": "b1", "slug": "sin-restricciones", "title": "Sin restricciones",
         "artistId": "a1", "year": 2004, "coverUrl": "/media/covers/sin-restricciones.jpg"},
        {"id": "b2", "slug": "el-disco-de-tu-corazon", "title": "El disco de tu corazón",
         "artistId": "a1", "year": 2007, "coverUrl": "/media/covers/placeholder.png"},
        {"id": "b3", "slug": "in-rainbows", "title": "In Rainbows",
         "artistId": "a2", "year": 2007, "coverUrl": "/media/covers/in-rainbows.jpg"},
    ],
    "tracks": [
        {"id": "t1", "slug": "miranda", "title": "Traición", "artistId": "a1", "albumId": "b1"},
        {"id": "t2", "slug": "hola", "title": "Hola", "artistId": "a1", "albumId": "b2"},
        # Entró desde "Pelo Music Group - Miranda! Don.mp3": el slug conserva
        # el rastro del canal aunque el título ya esté corregido.
        {"id": "t4", "slug": "miranda-don", "title": "Don", "artistId": "a1", "albumId": "b1"},
        {"id": "t3", "slug": "weird-fishes-arpeggi", "title": "Weird Fishes  Arpeggi",
         "artistId": "a2", "albumId": "b3"},
    ],
}


def _catalogo() -> Catalog:
    return Catalog.from_payload(PAYLOAD)


def _record(**extra) -> TrackRecord:
    base = dict(url="https://x", title="Hola", artist="Miranda!", duration=186,
                bitrate=192, codec="MP3", file_name="a.mp3")
    base.update(extra)
    return TrackRecord(**base)


def test_an_absent_catalog_answers_i_dont_know() -> None:
    """Sin catálogo nada debe romperse: solo deja de haber sugerencias."""
    vacio = Catalog.empty()
    assert not vacio
    assert vacio.artist_name("Miranda!") is None
    assert vacio.genres("Miranda!") == []
    assert vacio.find(artist="Miranda!", title="Hola") is None
    assert canonicalise(_record(), vacio) == []


def test_the_artist_name_is_canonicalised() -> None:
    """"MIRANDA!" y "miranda" son el mismo artista que ya existe."""
    catalogo = _catalogo()
    assert catalogo.artist_name("MIRANDA!") == "Miranda!"
    assert catalogo.artist_name("miranda") == "Miranda!"
    assert catalogo.artist_name("Duki") is None


def test_an_album_is_recognised_without_its_accents() -> None:
    """El caso que duplicaba discos: la misma obra escrita sin tilde."""
    catalogo = _catalogo()
    assert catalogo.album_title("Miranda!", "El disco de tu corazon") == "El disco de tu corazón"
    assert catalogo.album_year("Miranda!", "el disco de tu corazon") == 2007


def test_a_placeholder_does_not_count_as_a_cover() -> None:
    """Si el disco quedó con la portada de relleno, sí hay que volver a buscarla."""
    catalogo = _catalogo()
    assert catalogo.has_cover("Miranda!", "Sin restricciones")
    assert not catalogo.has_cover("Miranda!", "El disco de tu corazón")
    assert not catalogo.has_cover("Miranda!", "Un disco que no existe")


def test_a_reversed_filename_still_finds_its_track() -> None:
    """«Traición - Miranda!.mp3» dejó artista y título cruzados."""
    catalogo = _catalogo()
    encontrada = catalogo.find(artist="Traición", title="Miranda!")
    assert encontrada is not None
    assert encontrada.title == "Traición"
    assert encontrada.artist == "Miranda!"


def test_a_published_track_keeps_the_slug_it_was_published_with() -> None:
    """Corregir el título no debe convertirla en una pista nueva al importar.

    "Traición - Miranda!.mp3" entró en Pulse con el slug "miranda". Si al
    arreglar el título el slug pasara a "traicion", el importador insertaría
    una segunda pista en vez de actualizar la que ya existe.
    """
    registro = _record(title="Miranda!", artist="Traición")
    assert registro.slug == "traicion-miranda", "sin publicar, el slug se deriva"

    canonicalise(registro, _catalogo())

    assert registro.title == "Traición"
    assert registro.slug == "miranda", "publicada, conserva el slug con el que entró"


def test_an_unpublished_track_still_follows_its_title() -> None:
    """Mientras no esté publicada, corregir el título sí renombra el slug."""
    registro = _record(title="Kid A", artist="Radiohead")
    assert registro.slug == "radiohead-kid-a"
    registro.title = "Everything In Its Right Place"
    assert registro.slug == "radiohead-everything-in-its-right-place"


def test_two_artists_can_share_a_song_title() -> None:
    """El motivo de que el slug lleve el artista delante.

    En Postgres el slug de pista es único global. Sin el artista, la segunda
    «Yellow» no crearía una pista nueva: sustituiría a la de Coldplay,
    apuntándola a otro archivo y sin un solo error por consola.
    """
    coldplay = _record(title="Yellow", artist="Coldplay")
    otros = _record(title="Yellow", artist="Otra Banda")

    assert coldplay.slug != otros.slug
    assert coldplay.slug == "coldplay-yellow"
    assert otros.slug == "otra-banda-yellow"


def test_two_artists_can_share_an_album_title() -> None:
    """Lo mismo con los discos: «Grandes éxitos» lo tiene medio mundo."""
    uno = _record(title="A", artist="Coldplay", album="Greatest Hits")
    otro = _record(title="B", artist="Placebo", album="Greatest Hits")

    assert uno.album_slug != otro.album_slug
    assert uno.album_slug == "coldplay-greatest-hits"


def test_the_artist_is_canonical_before_the_file_is_named() -> None:
    """De record.artist sale el nombre del archivo, así que se ajusta antes."""
    registro = _record(title="Hola", artist="MIRANDA!")
    ajustes = canonicalise(registro, _catalogo())

    assert "artista" in ajustes
    assert registro.artist == "Miranda!"


def test_the_catalog_never_swaps_one_album_for_another() -> None:
    """Si la fuente afirmó un disco, no es el catálogo quien lo desmiente."""
    registro = _record(title="Hola", artist="Miranda!", album="Un directo cualquiera")
    canonicalise(registro, _catalogo())
    assert registro.album == "Un directo cualquiera"


def test_the_uploader_channel_does_not_hide_the_real_artist() -> None:
    """"Pelo Music Group - Miranda! Don" es "Don", de Miranda!.

    Ni el artista ni el título coinciden con nada publicado; lo único que los
    une es que el slug derivado es el mismo, y que "Miranda!" aparece en el
    título. Con ambas cosas, la coincidencia es de fiar.
    """
    registro = _record(title="Miranda! Don", artist="Pelo Music Group")
    canonicalise(registro, _catalogo())

    assert registro.artist == "Miranda!"
    assert registro.title == "Don"
    assert registro.slug == "miranda-don"


def test_two_songs_with_the_same_name_are_not_confused() -> None:
    """El riesgo de fiarse del slug a secas, y por qué se exige corroboración.

    Otro grupo saca su propia "Hola". El slug derivado choca de lleno con el de
    la de Miranda!, que sí está publicada, pero nada en la fuente menciona a
    Miranda!: son dos canciones distintas y adoptar su slug la sustituiría.
    """
    registro = _record(title="Hola", artist="Otra Banda")
    ajustes = canonicalise(registro, _catalogo())

    assert ajustes == []
    assert registro.artist == "Otra Banda"
    assert registro.album is None
    assert registro.catalog_slug is None


def test_a_published_cover_is_not_downloaded_again() -> None:
    """El ahorro real: ni consulta ni descarga si el disco ya tiene portada."""
    registro = _record(title="Traición", artist="Miranda!",
                       album="Sin restricciones", year=2004)
    catalogo = _catalogo()

    # Sin catálogo habría que consultar, porque falta la portada en disco.
    assert needs_lookup(registro, covers_dir=Path("covers"))
    assert not needs_lookup(registro, covers_dir=Path("covers"), catalog=catalogo)

    client = FakeClient(MATCH)
    informe = enrich([registro], covers_dir=Path("covers"), client=client, catalog=catalogo)

    assert client.calls == [], "no debía consultarse MusicBrainz"
    assert informe.covers == 0


def test_a_placeholder_cover_is_still_worth_looking_up() -> None:
    """Lo contrario: si el disco quedó con la portada de relleno, se busca."""
    registro = _record(title="Hola", artist="Miranda!",
                       album="El disco de tu corazón", year=2007)
    assert needs_lookup(registro, covers_dir=Path("covers"), catalog=_catalogo())


def test_the_catalog_resolves_what_would_have_been_a_query() -> None:
    """Álbum y año salen del catálogo, y eso se cuenta como consulta ahorrada."""
    registro = _record(title="Traición", artist="Miranda!")
    client = FakeClient(MATCH)
    informe = enrich([registro], client=client, catalog=_catalogo())

    assert registro.album == "Sin restricciones"
    assert registro.year == 2004
    assert client.calls == []
    assert informe.from_catalog == 1


def test_genres_reach_the_api_from_the_catalog() -> None:
    """La causa de que medio catálogo esté en «Sin clasificar»."""
    registro = _record(title="Hola", artist="Miranda!", album="El disco de tu corazón",
                       year=2007, duration=186, file_name="a.mp3")

    sin_catalogo = publish._payload(registro, None)
    assert sin_catalogo["artist"]["genres"] == []

    con_catalogo = publish._payload(registro, _catalogo())
    assert con_catalogo["artist"]["genres"] == ["Pop"]


def test_an_already_published_track_is_skipped_not_failed() -> None:
    """El lote debe omitirla como omite un archivo existente, no darla por error."""
    assert issubclass(AlreadyPublished, FileExistsError)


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
