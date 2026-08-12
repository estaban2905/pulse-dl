"""Adquisición del audio mediante yt-dlp.

Estrategia: pedir siempre el mejor stream de audio disponible y convertir
después, en vez de elegir de entrada un stream ya degradado. La descarga ocurre
en una carpeta temporal y el archivo solo se mueve a `audio/` cuando está
completo y verificado, de modo que una interrupción nunca deja restos a medias
en la biblioteca.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .catalog import Catalog, canonicalise
from .config import AudioFormat, OnDuplicate, Settings
from .events import Progress
from .metadata import from_source_info
from .models import TrackRecord
from .titles import safe_filename
from .tools import ffmpeg_dir

ProgressCallback = Callable[[Progress], None]
StageCallback = Callable[[str], None]


class AlreadyPublished(FileExistsError):
    """La pista ya está en el catálogo de Pulse.

    Hereda de FileExistsError a propósito: para el lote es el mismo caso que un
    archivo ya presente en disco —se omite, no se falla—, pero conviene poder
    distinguirlo para explicar por qué.
    """


class _SilentLogger:
    """Descarta la salida propia de yt-dlp.

    `quiet` no silencia los errores: yt-dlp los escribe igualmente en stderr, lo
    que duplicaría cada fallo, una vez suyo y otra nuestra. Los errores ya viajan
    como excepción, así que aquí solo hay que callarlos.
    """

    def debug(self, message: str) -> None: ...
    def info(self, message: str) -> None: ...
    def warning(self, message: str) -> None: ...
    def error(self, message: str) -> None: ...


class DownloadFailed(RuntimeError):
    """La descarga de una URL concreta no pudo completarse."""


# yt-dlp colorea sus mensajes; los códigos ANSI ensucian el registro y los logs.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


# Fallos frecuentes cuya causa real no se deduce del mensaje original.
_HINTS: tuple[tuple[str, str], ...] = (
    (
        "could not copy",
        "Cierra el navegador por completo y vuelve a intentarlo: mantiene "
        "bloqueada su base de datos de cookies mientras está abierto.",
    ),
    (
        "failed to decrypt",
        "Windows cifra las cookies de Chrome y Edge, y yt-dlp no siempre puede "
        "leerlas. Usa Firefox, o exporta las cookies a un archivo con una "
        "extensión del navegador y pásalo con --cookies.",
    ),
    (
        "sign in to confirm",
        "YouTube pide verificar la sesión. Elige un navegador en «Cookies de:» "
        "(o usa --cookies-from-browser) con la sesión de YouTube iniciada.",
    ),
    (
        "looks truncated",
        "La URL está incompleta. Cópiala otra vez entera desde el navegador.",
    ),
    (
        "video unavailable",
        "El vídeo no está disponible: puede ser privado, eliminado o "
        "bloqueado en tu país.",
    ),
    (
        "is not a valid url",
        "Eso no parece una URL. Revisa lo que pegaste.",
    ),
)


def clean_error(text: str) -> str:
    """Mensaje de error legible, con una pista de qué hacer cuando la hay.

    Los errores de yt-dlp describen el síntoma técnico pero no la acción que lo
    resuelve, y algunos de los más frecuentes tienen una solución concreta.
    """
    cleaned = _ANSI.sub("", str(text)).strip()
    cleaned = cleaned.removeprefix("ERROR:").strip()

    lowered = cleaned.lower()
    for signature, hint in _HINTS:
        if signature in lowered:
            return f"{cleaned}\n→ {hint}"
    return cleaned


# YouTube atiende cada «cliente» de forma distinta y dispara la verificación
# anti-bot de manera intermitente: la misma sesión puede completar una descarga
# y bloquear la siguiente. Probar varios clientes evita las cookies en la
# mayoría de los casos. El orden sale de medir contra vídeos reales bloqueados.
FALLBACK_CLIENTS: tuple[str, ...] = (
    "android", "tv", "web_safari", "ios", "mweb", "android_vr", "tv_simply",
)

# Fallos que merecen reintentarse con otro cliente. Un vídeo privado o
# eliminado no está aquí: insistir no lo haría aparecer.
_RETRY_WITH_ANOTHER_CLIENT = (
    "sign in to confirm",
    "needs to be reloaded",
    "requested format is not available",
    "failed to extract any player response",
    "unable to extract player",
    "content isn't available",
    "player response",
)


def _is_client_problem(error: Exception) -> bool:
    lowered = _ANSI.sub("", str(error)).lower()
    return any(signature in lowered for signature in _RETRY_WITH_ANOTHER_CLIENT)


def _client_variants(settings: Settings) -> list[tuple[str, dict[str, Any]]]:
    """Un juego de opciones por cliente a probar, en orden."""
    clients = settings.player_clients or FALLBACK_CLIENTS
    return [
        (client, {"extractor_args": {"youtube": {"player_client": [client]}}})
        for client in clients
    ]


def _base_opts(settings: Settings) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "format": "bestaudio/best",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "consoletitle": False,
        "noplaylist": not settings.expand_playlists,
        "ignoreerrors": False,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "restrictfilenames": False,
        "windowsfilenames": True,
        "logger": _SilentLogger(),
    }
    directory = settings.ffmpeg_location or ffmpeg_dir()
    if directory:
        opts["ffmpeg_location"] = str(directory)
    if settings.cookies_file:
        opts["cookiefile"] = str(settings.cookies_file)
    if settings.cookies_from_browser:
        # La tupla es (navegador, perfil, llavero, contenedor); basta el primero.
        opts["cookiesfrombrowser"] = (settings.cookies_from_browser,)
    opts.update(settings.extra_ytdlp_opts)
    return opts


def _postprocessors(settings: Settings) -> list[dict[str, Any]]:
    if settings.audio_format is AudioFormat.ORIGINAL:
        return []
    processors: list[dict[str, Any]] = [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": settings.audio_format.value,
            "preferredquality": settings.resolved_quality(),
        }
    ]
    if settings.embed_thumbnail:
        processors.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    return processors


def fetch_info(url: str, settings: Settings) -> dict[str, Any]:
    """Obtiene la metadata sin descargar, probando clientes hasta que uno responda."""
    last: Exception | None = None

    for _, variant in _client_variants(settings):
        opts = _base_opts(settings) | {"skip_download": True} | variant
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except DownloadError as error:
            if not _is_client_problem(error):
                raise DownloadFailed(clean_error(error)) from error
            last = error
            continue

        if info is not None:
            return info
        last = last or DownloadFailed("la fuente no devolvió información")

    raise DownloadFailed(clean_error(last) if last else "no se pudo obtener información")


def expand(url: str, settings: Settings) -> list[str]:
    """Convierte la URL de una lista en las URLs de sus elementos."""
    opts = _base_opts(settings) | {
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
    }
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as error:
        raise DownloadFailed(clean_error(error)) from error

    if not info or info.get("_type") not in ("playlist", "multi_video"):
        return [url]
    entries = [entry for entry in (info.get("entries") or []) if entry]
    return [entry.get("url") or entry.get("webpage_url") or url for entry in entries]


def _target_name(record: TrackRecord, extension: str) -> str:
    if record.artist:
        stem = f"{record.artist} - {record.title}"
    else:
        stem = record.title
    return safe_filename(f"{stem}.{extension}")


def _resolve_collision(target: Path, policy: OnDuplicate) -> Path | None:
    """Aplica la política de duplicados. None significa «no descargar»."""
    if not target.exists():
        return target
    if policy is OnDuplicate.SKIP:
        return None
    if policy is OnDuplicate.OVERWRITE:
        return target
    counter = 2
    while True:
        candidate = target.with_name(f"{target.stem} ({counter}){target.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def download(
    url: str,
    settings: Settings,
    *,
    on_progress: ProgressCallback | None = None,
    on_stage: StageCallback | None = None,
    info: dict[str, Any] | None = None,
    catalog: Catalog | None = None,
) -> TrackRecord:
    """Descarga una URL y devuelve la ficha de la pista resultante."""
    settings.ensure_dirs()

    if info is None:
        if on_stage:
            on_stage("obteniendo información")
        info = fetch_info(url, settings)

    record = from_source_info(info, url)

    # Antes de tocar el disco: el catálogo puede corregir el nombre del artista,
    # y de él sale el nombre del archivo. Sin esto, un vídeo subido por un canal
    # con otro nombre acaba en "Pelo Music Group - Miranda! Don.mp3".
    canonicalise(record, catalog)

    # Consultar la información no cuesta ancho de banda; descargar el audio, sí.
    # Este es el punto en que ya sabemos qué es la pista y todavía no bajamos
    # nada, así que es donde toca preguntarse si vale la pena.
    if catalog is not None and settings.on_duplicate is OnDuplicate.SKIP:
        publicada = catalog.find(artist=record.artist, title=record.title)
        if publicada is not None:
            raise AlreadyPublished(
                f"«{publicada.title}» de {publicada.artist} ya está publicada en Pulse"
            )

    parsed_slug = record.slug

    extension = (
        settings.audio_format.value
        if settings.audio_format is not AudioFormat.ORIGINAL
        else (info.get("ext") or "m4a")
    )
    final_name = _target_name(record, extension)
    destination = _resolve_collision(settings.audio_dir / final_name, settings.on_duplicate)
    if destination is None:
        raise FileExistsError(final_name)

    work_dir = settings.temp_dir / (info.get("id") or parsed_slug)
    work_dir.mkdir(parents=True, exist_ok=True)

    def progress_hook(status: dict[str, Any]) -> None:
        if status.get("status") == "downloading" and on_progress:
            on_progress(
                Progress(
                    downloaded_bytes=status.get("downloaded_bytes") or 0,
                    total_bytes=status.get("total_bytes")
                    or status.get("total_bytes_estimate"),
                    speed=status.get("speed"),
                    eta=status.get("eta"),
                )
            )
        elif status.get("status") == "finished" and on_stage:
            on_stage("convirtiendo")

    base = _base_opts(settings) | {
        "outtmpl": {"default": str(work_dir / "%(id)s.%(ext)s")},
        "postprocessors": _postprocessors(settings),
        "progress_hooks": [progress_hook],
        "writethumbnail": settings.embed_thumbnail,
    }

    if on_stage:
        on_stage("descargando")

    # La verificación anti-bot puede aparecer entre una descarga y la siguiente,
    # así que aquí también hay que poder cambiar de cliente.
    result = None
    last: Exception | None = None
    for client, variant in _client_variants(settings):
        try:
            with YoutubeDL(base | variant) as ydl:
                result = ydl.extract_info(url, download=True)
            break
        except DownloadError as error:
            # Cada intento deja restos parciales que no sirven al siguiente.
            for leftover in work_dir.glob("*"):
                leftover.unlink(missing_ok=True)
            if not _is_client_problem(error):
                shutil.rmtree(work_dir, ignore_errors=True)
                raise DownloadFailed(clean_error(error)) from error
            last = error
            if on_stage:
                on_stage(f"reintentando ({client} falló)")

    if result is None:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise DownloadFailed(
            clean_error(last) if last else "ningún cliente pudo completar la descarga"
        )

    produced = _locate_output(result, work_dir, extension)
    if produced is None:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise DownloadFailed("la descarga terminó sin producir un archivo de audio")

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(produced), str(destination))
    shutil.rmtree(work_dir, ignore_errors=True)

    record.file_name = destination.name
    record.file_path = destination
    return record


def _locate_output(result: dict[str, Any] | None, work_dir: Path, extension: str) -> Path | None:
    """Encuentra el archivo final, que cambia de nombre tras la conversión."""
    if result:
        for download_info in result.get("requested_downloads") or []:
            candidate = download_info.get("filepath")
            if candidate and Path(candidate).is_file():
                return Path(candidate)

    matches = sorted(work_dir.glob(f"*.{extension}"))
    if matches:
        return matches[0]
    # Como último recurso, el archivo de audio más grande que haya quedado.
    leftovers = [p for p in work_dir.iterdir() if p.is_file() and p.suffix != ".part"]
    if leftovers:
        return max(leftovers, key=lambda p: p.stat().st_size)
    return None
