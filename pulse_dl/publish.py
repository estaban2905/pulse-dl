"""Envía a Pulse las pistas descargadas, por HTTP.

Sustituye a copiar carpetas y ejecutar el importador a mano: el audio y la
portada viajan en la misma petición que los datos, así que los dos proyectos
dejan de necesitar el mismo disco y esto sigue funcionando con la API
desplegada en cualquier sitio.

Qué publica, según el modo:

  · **lo nuevo** — solo lo que el catálogo aún no tiene. Es el uso normal.
  · **todo**     — reenvía la biblioteca entera. Sirve para rehacer un catálogo
                   desde cero, y es barato: reenviar es idempotente por slug.

La API decide si una pista queda publicada o en espera; aquí solo se informa de
lo que respondió, para no tener dos criterios de «completa» que se separen.
"""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import Catalog, CatalogUnavailable, resolve
from .config import Settings
from .models import TrackRecord, cover_path_for

ADMIN_TRACKS_ENDPOINT = "http://localhost:4000/v1/admin/tracks"
TOKEN_ENV = "PULSE_ADMIN_TOKEN"
TOKEN_HEADER = "x-pulse-admin-token"

Progress = Callable[[int, int, str], None]


class MissingToken(RuntimeError):
    """Sin credencial no se puede publicar, y decirlo pronto ahorra la subida."""


@dataclass
class PublishReport:
    published: list[str] = field(default_factory=list)
    # Entraron pero la API las dejó en espera: les falta algo que ella exige.
    pending: list[tuple[str, list[str]]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    # El mismo audio, byte a byte, que algo ya publicado con otro nombre.
    duplicates: list[tuple[str, str]] = field(default_factory=list)
    # Archivos borrados de local tras confirmar que la API los tiene.
    removed: int = 0
    freed_bytes: int = 0

    @property
    def summary(self) -> str:
        partes = [f"{len(self.published)} publicadas"]
        if self.pending:
            partes.append(f"{len(self.pending)} en espera")
        if self.duplicates:
            partes.append(f"{len(self.duplicates)} duplicadas")
        if self.failed:
            partes.append(f"{len(self.failed)} con error")
        if self.removed:
            partes.append(f"{self.removed} borradas de local ({self.freed_bytes / 1024 / 1024:.0f} MB)")
        return " · ".join(partes)


def token_from_env() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        raise MissingToken(
            f"falta la variable {TOKEN_ENV}. Es el mismo valor que tiene "
            f"pulse-api en su .env."
        )
    return token


def pending_upload(records: list[TrackRecord], catalog: Catalog | None) -> list[TrackRecord]:
    """Las que la API todavía no tiene.

    Sin catálogo no se responde «todas»: eso es lo que convertía una API caída en
    una resubida de la biblioteca entera. No saber qué hay publicado no es
    permiso para subirlo todo otra vez, así que se corta aquí.
    """
    if not catalog:
        raise CatalogUnavailable(
            "no hay catálogo con el que comparar: publicar ahora reenviaría "
            "pistas que ya están subidas. Comprueba que pulse-api responde."
        )
    return [r for r in records if resolve(r, catalog) is None]


def _multipart(fields: dict[str, str], files: dict[str, Path]) -> tuple[bytes, str]:
    """Construye el cuerpo a mano: no merece una dependencia nueva."""
    boundary = f"----pulse-dl-{uuid.uuid4().hex}"
    partes: list[bytes] = []

    for nombre, valor in fields.items():
        partes.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{nombre}"\r\n\r\n'
            f"{valor}\r\n".encode()
        )

    for nombre, ruta in files.items():
        tipo = mimetypes.guess_type(ruta.name)[0] or "application/octet-stream"
        partes.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{nombre}"; filename="{ruta.name}"\r\n'
            f"Content-Type: {tipo}\r\n\r\n".encode()
        )
        partes.append(ruta.read_bytes())
        partes.append(b"\r\n")

    partes.append(f"--{boundary}--\r\n".encode())
    return b"".join(partes), f"multipart/form-data; boundary={boundary}"


def _payload(record: TrackRecord, catalog: Catalog | None) -> dict:
    """Los datos que acompañan al audio.

    Artista y álbum viajan con el slug **con el que ya están publicados** si el
    catálogo los conoce, y solo con el derivado cuando son nuevos. Enviar el
    derivado a secas creaba una entidad paralela: un «coldplay-parachutes» al
    lado del «parachutes» que ya existía, dejando el original sin pistas.
    """
    generos = catalog.genres(record.artist) if catalog else []
    artist_slug = (catalog.artist_slug(record.artist) if catalog else None) or record.artist_slug
    album_slug = (catalog.album_slug(record.artist, record.album) if catalog else None) or record.album_slug

    return {
        "slug": record.slug,
        "title": record.title,
        "duration": record.duration,
        "artist": {
            "slug": artist_slug,
            "name": record.artist,
            "genres": generos,
        },
        "album": None if not record.album else {
            "slug": album_slug,
            "title": record.album,
            "year": record.year,
        },
        "genre": generos[0] if generos else None,
    }


def _send(record: TrackRecord, catalog: Catalog | None, settings: Settings,
          token: str, url: str, timeout: int) -> dict:
    archivos = {"audio": Path(record.file_path)}

    portada = cover_path_for(record.album, settings.covers_dir)
    if record.cover_path and Path(record.cover_path).is_file():
        archivos["cover"] = Path(record.cover_path)
    elif portada and portada.is_file():
        archivos["cover"] = portada

    cuerpo, tipo = _multipart(
        {"data": json.dumps(_payload(record, catalog), ensure_ascii=False)}, archivos
    )
    peticion = urllib.request.Request(
        url, data=cuerpo, headers={"Content-Type": tipo, TOKEN_HEADER: token}
    )
    with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
        return json.loads(respuesta.read().decode("utf-8"))


def publish(
    records: list[TrackRecord],
    settings: Settings,
    *,
    token: str | None = None,
    url: str = ADMIN_TRACKS_ENDPOINT,
    catalog: Catalog | None = None,
    only_new: bool = True,
    on_progress: Progress | None = None,
    dry_run: bool = False,
    drop_local: bool = True,
    timeout: int = 180,
) -> PublishReport:
    """Publica las pistas. Un fallo en una no detiene las demás."""
    report = PublishReport()

    candidatas = [r for r in records if r.selected and r.file_path and Path(r.file_path).is_file()]
    if only_new:
        candidatas = pending_upload(candidatas, catalog)

    if dry_run:
        report.published = [f"{r.artist} — {r.title}" for r in candidatas]
        return report

    token = token or token_from_env()

    for indice, record in enumerate(candidatas, start=1):
        etiqueta = f"{record.artist} — {record.title}"
        if on_progress:
            on_progress(indice, len(candidatas), etiqueta)

        try:
            respuesta = _send(record, catalog, settings, token, url, timeout)
        except urllib.error.HTTPError as error:
            detalle = error.read().decode("utf-8", "replace")[:300]
            try:
                detalle = json.loads(detalle).get("message", detalle)
            except json.JSONDecodeError:
                pass

            # 409 es «este audio ya está publicado con otro nombre»: el archivo
            # local es un duplicado exacto de algo que ya subiste. No es un
            # fallo que reintentar, así que se cuenta aparte y su copia local
            # se puede borrar igual que la de una subida buena.
            if error.code == 409:
                report.duplicates.append((etiqueta, detalle))
                if drop_local:
                    liberado = _drop_local(record)
                    if liberado:
                        report.removed += 1
                        report.freed_bytes += liberado
                continue

            report.failed.append((etiqueta, f"HTTP {error.code}: {detalle}"))
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            report.failed.append((etiqueta, str(error)))
            continue

        # El slug es de la API a partir de ahora: reenviar actualizará esta
        # misma pista en vez de crear otra.
        if respuesta.get("slug"):
            record.catalog_slug = respuesta["slug"]

        if respuesta.get("isPublished"):
            report.published.append(etiqueta)
        else:
            report.pending.append((etiqueta, list(respuesta.get("pending") or [])))

        # La API ya guardó el audio —publicada o en espera, en los dos casos lo
        # tiene—, así que la copia local deja de ser una segunda fuente de
        # verdad y pasa a ser un duplicado. Se borra solo tras confirmar la
        # respuesta: un fallo más arriba hizo `continue` y no llega aquí.
        if drop_local:
            liberado = _drop_local(record)
            if liberado:
                report.removed += 1
                report.freed_bytes += liberado

    return report


def _drop_local(record: TrackRecord) -> int:
    """Borra el audio ya subido. Devuelve los bytes liberados, 0 si no pudo.

    No propaga errores: la pista está a salvo en la API, y no poder borrar un
    archivo es un problema de limpieza, no motivo para dar por fallida una
    subida que salió bien.
    """
    ruta = Path(record.file_path) if record.file_path else None
    if not ruta or not ruta.is_file():
        return 0
    try:
        tamaño = ruta.stat().st_size
        ruta.unlink()
    except OSError:
        return 0
    record.notes.append("audio borrado de local: ya vive en la API")
    return tamaño


ADMIN_ALBUMS_ENDPOINT = ADMIN_TRACKS_ENDPOINT.replace("/tracks", "/albums")


def _patch_admin(url: str, cuerpo: dict, *, token: str, timeout: int = 30) -> dict:
    """PATCH contra la API de administración, con el error ya legible."""
    peticion = urllib.request.Request(
        url, data=json.dumps(cuerpo).encode("utf-8"), method="PATCH",
        headers={"Content-Type": "application/json", TOKEN_HEADER: token},
    )
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
            return json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detalle = error.read().decode("utf-8", "replace")[:200]
        try:
            detalle = json.loads(detalle).get("message", detalle)
        except json.JSONDecodeError:
            pass
        raise RuntimeError(f"HTTP {error.code}: {detalle}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RuntimeError(str(error)) from error


def set_album_year(album_id: str, year: int, *, token: str,
                   url: str = ADMIN_ALBUMS_ENDPOINT, timeout: int = 30) -> dict:
    """Pone el año a un disco y devuelve cuántas pistas salieron de la espera.

    Es la única forma de rescatar una pista que la API dejó fuera del catálogo
    por «falta año»: el dato vive en el álbum, no en la pista, así que corregirlo
    aquí las publica todas de golpe en vez de obligar a resubir cada MP3.
    """
    return _patch_admin(f"{url}/{album_id}", {"year": year}, token=token, timeout=timeout)


def set_track_album(track_id: str, album_id: str, *, publicar: bool, token: str,
                    url: str = ADMIN_TRACKS_ENDPOINT, timeout: int = 30) -> dict:
    """Mueve una pista a otro disco. El artista pasa a ser el de ese disco.

    `publicar` va aparte y no se deduce en la API: `updateTrack` cambia el álbum
    pero **no toca `isPublished`**, así que una pista en espera movida a un disco
    con año se quedaría igual de atascada en su sitio nuevo. Lo decide quien
    llama, porque solo tiene sentido cuando el destino ya tiene año: publicar
    dentro de un disco sin fechar deja el catálogo diciendo año 0.
    """
    cuerpo: dict = {"albumId": album_id}
    if publicar:
        cuerpo["isPublished"] = True
    return _patch_admin(f"{url}/{track_id}", cuerpo, token=token, timeout=timeout)
