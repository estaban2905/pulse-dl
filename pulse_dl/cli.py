"""Interfaz de línea de comandos.

Es el motor completo sin interfaz gráfica y, a la vez, la superficie que la
mesa de trabajo consume: con `--json` cada cambio de estado sale como una línea
JSON independiente, apta para leer desde otro proceso.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, publish
from .catalog import Catalog, CatalogUnavailable
from .config import BROWSERS, QUALITY_PRESETS, AudioFormat, OnDuplicate, Settings
from .enrich import enrich
from .events import Event, Stage
from .pipeline import Batch
from .tools import missing_tools
from .urls import load_urls, parse_urls


def use_utf8() -> None:
    """Fuerza UTF-8 en la consola.

    La terminal de Windows sigue anunciando cp1252, que no sabe representar las
    barras ni los símbolos de estado y aborta el proceso al intentar escribirlos.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _human_size(num_bytes: float | None) -> str:
    if not num_bytes:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


def _bar(percent: float | None, width: int = 24) -> str:
    if percent is None:
        return "░" * width
    filled = int(width * percent / 100)
    return "█" * filled + "░" * (width - filled)


class HumanReporter:
    """Salida legible en terminal, una línea viva por elemento."""

    def __init__(self, total: int) -> None:
        self.total = total
        self._last_index: int | None = None

    def __call__(self, event: Event) -> None:
        if event.kind == "progreso":
            percent = event.payload.get("percent")
            speed = event.payload.get("speed")
            speed_text = f"{_human_size(speed)}/s" if speed else "—"
            eta = event.payload.get("eta")
            eta_text = f"{eta}s" if eta else "—"
            line = (
                f"  [{event.index}/{self.total}] {_bar(percent)} "
                f"{percent or 0:5.1f}%  {speed_text:>10}  ETA {eta_text:>5}"
            )
            sys.stderr.write("\r" + line.ljust(78))
            sys.stderr.flush()
            self._last_index = event.index
            return

        if self._last_index is not None:
            sys.stderr.write("\r" + " " * 78 + "\r")
            self._last_index = None

        if event.kind == "estado":
            if event.stage is Stage.DONE:
                payload = event.payload
                detail = (
                    f"{payload.get('bitrate') or '?'}k  "
                    f"{payload.get('duration', 0) // 60}:{payload.get('duration', 0) % 60:02d}"
                )
                flag = "  ⚠ revisar" if payload.get("needsReview") else ""
                print(f"  ✓ [{event.index}/{self.total}] {event.title}  {detail}{flag}")
            elif event.stage is Stage.FAILED:
                print(f"  ✗ [{event.index}/{self.total}] {event.message}", file=sys.stderr)
            elif event.stage is Stage.SKIPPED:
                print(f"  – [{event.index}/{self.total}] {event.message or 'omitida'}")
        elif event.kind in ("expandida", "aviso"):
            print(f"  · {event.message}")
        elif event.kind == "resumen":
            print(f"\n{event.message}")


def _json_reporter(event: Event) -> None:
    print(event.to_json(), flush=True)


def _load_catalog(settings: Settings, *, quiet: bool = False) -> Catalog | None:
    """Pregunta a la API qué hay publicado.

    Se consulta a la API, no a un archivo: un snapshot en disco envejece en
    cuanto alguien publica algo, y creerle es lo que hacía volver a bajar
    pistas que ya estaban subidas. Es la misma fuente que usan la ventana,
    `publicar` y `recover`, así que los cuatro ven lo mismo.

    Aquí, a diferencia de al publicar, no tenerlo **no** es motivo para parar:
    sin catálogo se descarga igual, solo que sin canonizar nombres ni omitir lo
    ya subido. Publicar sí corta, porque allí la ignorancia se traduciría en
    reenviar la biblioteca entera.
    """
    if not settings.use_catalog:
        return None
    try:
        token = publish.token_from_env()
        catalog = Catalog.from_admin_payload(
            Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
        )
    except (CatalogUnavailable, publish.MissingToken) as error:
        if not quiet:
            print(f"  · sin catálogo de Pulse: {error}", file=sys.stderr)
            print("    Sigo sin él: se descargará todo lo que pidas.", file=sys.stderr)
        return None

    if not catalog:
        return None

    if not quiet:
        print(f"Catálogo de Pulse: {catalog.summary}")
    return catalog


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pulse-dl",
        description="Descarga audio por lotes y genera el manifiesto para Pulse.",
    )
    parser.add_argument(
        "source",
        nargs="?",
        help="archivo .txt/.csv con URLs; si se omite, se leen de la entrada estándar",
    )
    parser.add_argument("-o", "--out", type=Path, default=Path.cwd() / "salida",
                        help="carpeta de destino (por defecto ./salida)")
    parser.add_argument("-f", "--format", choices=[f.value for f in AudioFormat],
                        default=AudioFormat.MP3.value, help="formato de salida")
    parser.add_argument("-q", "--quality", default="v2",
                        help=f"calidad: {', '.join(QUALITY_PRESETS)} (por defecto v2)")
    parser.add_argument("-c", "--concurrency", type=int, default=1,
                        help="descargas simultáneas (1 es lo más estable)")
    parser.add_argument("--cookies", type=Path, help="archivo de cookies en formato Netscape")
    parser.add_argument("--cookies-from-browser", choices=BROWSERS, metavar="NAVEGADOR",
                        help=f"leer cookies del navegador ({', '.join(BROWSERS)}). "
                             "Necesario cuando YouTube pide verificar que no eres un bot")
    parser.add_argument("--playlists", action="store_true",
                        help="expandir listas de reproducción en sus elementos")
    parser.add_argument("--on-duplicate", choices=[d.value for d in OnDuplicate],
                        default=OnDuplicate.SKIP.value)
    parser.add_argument("--thumbnail", action="store_true", help="incrustar la miniatura")
    parser.add_argument("--json", action="store_true",
                        help="emitir eventos como JSON por línea")
    parser.add_argument("--no-metadata", action="store_true",
                        help="no consultar MusicBrainz para álbum, año y portada")
    parser.add_argument("--no-catalog", action="store_true",
                        help="no contrastar con lo ya publicado en Pulse "
                             "(por defecto se consulta la API si hay token)")
    parser.add_argument("--version", action="version", version=f"pulse-dl {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    use_utf8()
    args = build_parser().parse_args(argv)

    faltantes = missing_tools()
    if faltantes:
        print(
            f"Falta {' y '.join(faltantes)}. Instálalo con:  winget install Gyan.FFmpeg",
            file=sys.stderr,
        )
        return 2

    if args.source:
        source_path = Path(args.source)
        if not source_path.is_file():
            print(f"No existe el archivo: {source_path}", file=sys.stderr)
            return 2
        url_list = load_urls(source_path)
    else:
        if sys.stdin.isatty():
            print("Pega las URLs y termina con Ctrl+Z (Windows) o Ctrl+D:", file=sys.stderr)
        url_list = parse_urls(sys.stdin.read())

    if not args.json:
        print(f"URLs: {url_list.summary}", flush=True)
        for bad in url_list.invalid:
            print(f"  ! no parece una URL: {bad}", file=sys.stderr, flush=True)
        for cut in url_list.truncated:
            print(f"  ⚠ parece cortada al copiar: {cut}", file=sys.stderr, flush=True)

    if not url_list.valid:
        print("No hay ninguna URL válida que procesar.", file=sys.stderr)
        return 1

    settings = Settings(
        out_dir=args.out,
        audio_format=AudioFormat(args.format),
        quality=args.quality,
        concurrency=args.concurrency,
        cookies_file=args.cookies,
        cookies_from_browser=args.cookies_from_browser,
        expand_playlists=args.playlists,
        on_duplicate=OnDuplicate(args.on_duplicate),
        embed_thumbnail=args.thumbnail,
        lookup_metadata=not args.no_metadata,
        use_catalog=not args.no_catalog,
    )
    problems = settings.validate()
    if problems:
        for problem in problems:
            print(f"Configuración: {problem}", file=sys.stderr)
        return 2

    catalog = _load_catalog(settings, quiet=args.json)

    reporter = _json_reporter if args.json else HumanReporter(len(url_list.valid))
    batch = Batch(settings, reporter, catalog)

    try:
        result = batch.run(url_list.valid)
    except KeyboardInterrupt:
        batch.cancel()
        print("\nInterrumpido.", file=sys.stderr)
        return 130

    if settings.lookup_metadata and result.records:
        def on_lookup(index: int, record, state: str) -> None:
            if args.json:
                print(
                    Event(kind="metadata", index=index, title=record.title,
                          message=state).to_json(),
                    flush=True,
                )
            else:
                print(f"  · [{index}] {record.title} — {state}", flush=True)

        if not args.json:
            print("\nBuscando álbum, año y portada…")
        enrich_report = enrich(
            result.records,
            covers_dir=settings.covers_dir,
            catalog=catalog,
            on_progress=on_lookup,
        )
        if not args.json:
            print(f"  {enrich_report.summary}")

    # No se escribe ningún registro: el archivo en `audio/` es la anotación.
    # La mesa de revisión lo encuentra escaneando la carpeta y contrastándola
    # con la API, así que una descarga por terminal ya existe para ella sin que
    # haya que mantener un censo aparte que pueda contradecir al de la API.
    if result.records and not args.json:
        print(f"\n{len(result.records)} en {settings.audio_dir}")
        print("  Súbelas con:  python -m pulse_dl.publicar")

    if result.failures and not args.json:
        print("\nCon error:", file=sys.stderr)
        for url, detail in result.failures:
            print(f"  {url}\n    {detail}", file=sys.stderr)

    return 1 if result.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
