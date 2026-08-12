"""Envío de pistas a la API. Sin red: se intercepta la petición."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl import publish
from pulse_dl.catalog import Catalog, CatalogUnavailable
from pulse_dl.config import Settings
from pulse_dl.models import TrackRecord

PAYLOAD = {
    "artists": [{"id": "a1", "slug": "coldplay", "name": "Coldplay",
                 "genres": ["Rock alternativo"]}],
    "albums": [{"id": "b1", "slug": "parachutes", "title": "Parachutes",
                "artistId": "a1", "year": 2000,
                "coverUrl": "/media/covers/parachutes.jpg"}],
    "tracks": [{"id": "t1", "slug": "yellow", "title": "Yellow",
                "artistId": "a1", "albumId": "b1",
                "streamUrl": "http://x/stream"}],
}


def _catalogo() -> Catalog:
    return Catalog.from_payload(PAYLOAD)


def _pista(tmp: Path, titulo="Yellow", artista="Coldplay", album="Parachutes", **extra):
    audio = tmp / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    archivo = audio / f"{artista} - {titulo}.mp3"
    archivo.write_bytes(b"\xff\xfb" + b"\x00" * 2048)
    base = dict(url="u", title=titulo, artist=artista, album=album, year=2000,
                duration=272, codec="MP3", file_name=archivo.name, file_path=archivo)
    base.update(extra)
    return TrackRecord(**base)


def _interceptar(respuesta: dict | None = None) -> list[dict]:
    """Sustituye el envío real y guarda lo que se habría mandado."""
    enviados: list[dict] = []

    def falso(record, catalog, settings, token, url, timeout):
        enviados.append(publish._payload(record, catalog))
        return respuesta or {"slug": record.slug, "isPublished": True, "pending": []}

    publish._send = falso
    return enviados


def test_a_published_album_keeps_its_slug() -> None:
    """El fallo que creó un «coldplay-parachutes» al lado del «parachutes» real.

    El slug derivado lleva el artista delante, pero el álbum ya publicado no.
    Enviar el derivado creaba un álbum paralelo y dejaba el original sin pistas,
    con lo que desaparecía del catálogo.
    """
    with tempfile.TemporaryDirectory() as tmp:
        registro = _pista(Path(tmp))
        assert registro.album_slug == "coldplay-parachutes", "el derivado sí lo lleva"

        enviado = publish._payload(registro, _catalogo())
        assert enviado["album"]["slug"] == "parachutes"
        assert enviado["artist"]["slug"] == "coldplay"


def test_a_new_album_uses_the_derived_slug() -> None:
    """Lo que no está publicado sí estrena la convención nueva."""
    with tempfile.TemporaryDirectory() as tmp:
        registro = _pista(Path(tmp), titulo="Trouble", album="Un disco nuevo")
        enviado = publish._payload(registro, _catalogo())
        assert enviado["album"]["slug"] == "coldplay-un-disco-nuevo"


def test_only_new_skips_what_is_already_published() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registros = [_pista(raiz), _pista(raiz, titulo="Trouble")]
        pendientes = publish.pending_upload(registros, _catalogo())
        assert [r.title for r in pendientes] == ["Trouble"]


def test_it_sends_only_the_new_one() -> None:
    enviados = _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registros = [_pista(raiz), _pista(raiz, titulo="Trouble")]
        informe = publish.publish(registros, Settings(out_dir=raiz),
                                  token="x", catalog=_catalogo(),
                                  drop_local=False)

        assert len(enviados) == 1 and enviados[0]["title"] == "Trouble"
        assert informe.summary == "1 publicadas"


def test_without_a_catalog_it_refuses_instead_of_sending_everything() -> None:
    """El fallo que reenvió media biblioteca.

    Cuando la API se caía, el catálogo no se podía refrescar y `pending_upload`
    respondía «entonces todas son nuevas», así que volvía a subir lo que ya
    estaba. No saber qué hay publicado no es permiso para subirlo todo.
    """
    enviados = _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registros = [_pista(raiz), _pista(raiz, titulo="Trouble")]
        try:
            publish.publish(registros, Settings(out_dir=raiz), token="x", catalog=None)
        except CatalogUnavailable:
            pass
        else:
            raise AssertionError("publicó sin catálogo con el que comparar")

        assert enviados == [], "no debe enviarse nada sin catálogo"


def test_the_local_audio_is_dropped_once_the_api_has_it() -> None:
    """Un solo almacén de MP3: el de la API."""
    _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz, titulo="Trouble")
        archivo = Path(registro.file_path)
        assert archivo.is_file()

        informe = publish.publish([registro], Settings(out_dir=raiz),
                                  token="x", catalog=_catalogo())

        assert not archivo.exists(), "el audio ya vive en la API"
        assert informe.removed == 1 and informe.freed_bytes > 0


def test_a_pending_track_also_drops_its_local_audio() -> None:
    """En espera no es un fallo: la API guardó el audio igual."""
    _interceptar({"slug": "trouble", "isPublished": False, "pending": ["año"]})
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz, titulo="Trouble")
        archivo = Path(registro.file_path)

        publish.publish([registro], Settings(out_dir=raiz), token="x", catalog=_catalogo())
        assert not archivo.exists()


def test_a_byte_identical_duplicate_is_not_an_error() -> None:
    """La API responde 409 cuando ese audio ya está publicado con otro nombre.

    Antes salía como 500 —`storageKey` es único y el P2002 no se capturaba—, así
    que un duplicado exacto parecía una caída del servidor y se reintentaba
    eternamente. No es un fallo: no hay nada que subir, y la copia local sobra.
    """
    def duplicada(record, catalog, settings, token, url, timeout):
        raise urllib.error.HTTPError(
            url, 409, "Conflict", {},
            io.BytesIO(json.dumps({"message": "already published as 'x'"}).encode()),
        )

    publish._send = duplicada
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz, titulo="Trouble")
        archivo = Path(registro.file_path)

        informe = publish.publish([registro], Settings(out_dir=raiz),
                                  token="x", catalog=_catalogo())

        assert informe.failed == [], "un duplicado no es un fallo que reintentar"
        assert len(informe.duplicates) == 1
        assert not archivo.exists(), "la copia local de un duplicado sobra"
        assert "1 duplicadas" in informe.summary


def test_a_failed_upload_keeps_its_local_audio() -> None:
    """Si el envío falla, borrar el original perdería la pista para siempre."""
    def revienta(record, catalog, settings, token, url, timeout):
        raise OSError("conexión rechazada")

    publish._send = revienta
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz, titulo="Trouble")
        archivo = Path(registro.file_path)

        informe = publish.publish([registro], Settings(out_dir=raiz),
                                  token="x", catalog=_catalogo())

        assert archivo.is_file(), "una subida fallida no debe borrar el audio"
        assert len(informe.failed) == 1 and informe.removed == 0


def test_with_todo_it_sends_everything() -> None:
    enviados = _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        publish.publish([_pista(raiz), _pista(raiz, titulo="Trouble")],
                        Settings(out_dir=raiz), token="x",
                        catalog=_catalogo(), only_new=False)
        assert len(enviados) == 2


def test_a_track_left_pending_is_reported_not_counted_as_published() -> None:
    """La API decide si queda publicada; aquí solo se informa de lo que dijo."""
    _interceptar({"slug": "trouble", "isPublished": False, "pending": ["año", "género"]})
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        informe = publish.publish([_pista(raiz, titulo="Trouble")],
                                  Settings(out_dir=raiz), token="x", catalog=_catalogo())

        assert informe.published == []
        assert informe.pending[0][1] == ["año", "género"]
        assert "1 en espera" in informe.summary


def test_publishing_adopts_the_slug_the_api_returned() -> None:
    """Reenviar debe actualizar esa misma pista, no crear otra."""
    _interceptar({"slug": "trouble-oficial", "isPublished": True, "pending": []})
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz, titulo="Trouble")
        publish.publish([registro], Settings(out_dir=raiz), token="x", catalog=_catalogo())
        assert registro.catalog_slug == "trouble-oficial"


def test_unselected_and_missing_files_are_left_out() -> None:
    enviados = _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        desmarcada = _pista(raiz, titulo="A", selected=False)
        sin_archivo = _pista(raiz, titulo="B")
        sin_archivo.file_path.unlink()

        publish.publish([desmarcada, sin_archivo], Settings(out_dir=raiz),
                        token="x", catalog=_catalogo(), only_new=False)
        assert enviados == []


def test_the_dry_run_sends_nothing() -> None:
    enviados = _interceptar()
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        informe = publish.publish([_pista(raiz, titulo="Trouble")], Settings(out_dir=raiz),
                                  catalog=_catalogo(), dry_run=True)
        assert enviados == []
        assert len(informe.published) == 1


def test_without_a_token_it_says_so_before_uploading() -> None:
    import os
    _interceptar()
    guardado = os.environ.pop(publish.TOKEN_ENV, None)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            try:
                publish.publish([_pista(raiz, titulo="Trouble")], Settings(out_dir=raiz),
                                catalog=_catalogo())
            except publish.MissingToken as error:
                assert publish.TOKEN_ENV in str(error)
            else:
                raise AssertionError("debía avisar de que falta la credencial")
    finally:
        if guardado is not None:
            os.environ[publish.TOKEN_ENV] = guardado


def test_the_multipart_carries_the_audio_and_the_data() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _pista(raiz)
        cuerpo, tipo = publish._multipart(
            {"data": json.dumps({"slug": "yellow"})}, {"audio": registro.file_path}
        )
        assert tipo.startswith("multipart/form-data; boundary=")
        assert b'name="data"' in cuerpo and b'name="audio"' in cuerpo
        assert registro.file_path.read_bytes() in cuerpo


def _run() -> int:
    original = publish._send
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        publish._send = original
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
    publish._send = original
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())
