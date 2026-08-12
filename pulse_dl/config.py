"""Configuración del motor."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class AudioFormat(str, Enum):
    MP3 = "mp3"
    M4A = "m4a"
    OPUS = "opus"
    ORIGINAL = "original"


class OnDuplicate(str, Enum):
    SKIP = "omitir"
    OVERWRITE = "sobrescribir"
    COPY = "copia"


# Para MP3, yt-dlp acepta tanto una calidad VBR (0-9, menor es mejor) como un
# bitrate CBR en kbps. V2 ronda los 190 kbps con mejor reparto de bits que un
# CBR del mismo tamaño, y es el punto dulce para material que nace en ~130 kbps.
QUALITY_PRESETS: dict[str, str] = {
    "v0": "0",
    "v2": "2",
    "128": "128",
    "192": "192",
    "256": "256",
    "320": "320",
}

DEFAULT_QUALITY = "v2"

# Navegadores de los que yt-dlp sabe extraer cookies.
BROWSERS = (
    "firefox", "chrome", "edge", "brave", "chromium", "opera", "vivaldi", "whale",
)


@dataclass
class Settings:
    """Todo lo que el usuario puede ajustar antes de lanzar un lote."""

    out_dir: Path = Path.cwd() / "salida"
    audio_format: AudioFormat = AudioFormat.MP3
    quality: str = DEFAULT_QUALITY
    concurrency: int = 1
    cookies_file: Path | None = None
    # Navegador del que leer las cookies de sesión. Es lo que desbloquea la
    # verificación anti-bot de YouTube sin tener que exportar nada a mano.
    cookies_from_browser: str | None = None
    # Clientes de YouTube a probar, en orden. Vacío usa la lista por defecto.
    player_clients: tuple[str, ...] = ()
    expand_playlists: bool = False
    on_duplicate: OnDuplicate = OnDuplicate.SKIP
    embed_thumbnail: bool = False
    # Consultar MusicBrainz para rellenar álbum, año y portada.
    lookup_metadata: bool = True
    # Contrastar contra el catálogo ya publicado en Pulse antes de inventar
    # nombres, consultar metadata o volver a descargar lo que ya está.
    use_catalog: bool = True
    ffmpeg_location: Path | None = None
    extra_ytdlp_opts: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Normaliza los campos que pueden llegar como texto.

        AudioFormat y OnDuplicate heredan de `str`, y Qt los degrada a cadena al
        guardarlos como userData de un combo. Sin esta conversión, comparar con
        `is` falla en silencio y el primer `.value` lanza AttributeError.
        """
        if not isinstance(self.audio_format, AudioFormat):
            self.audio_format = AudioFormat(str(self.audio_format))
        if not isinstance(self.on_duplicate, OnDuplicate):
            self.on_duplicate = OnDuplicate(str(self.on_duplicate))
        if not isinstance(self.out_dir, Path):
            self.out_dir = Path(self.out_dir)
        if self.cookies_file is not None and not isinstance(self.cookies_file, Path):
            self.cookies_file = Path(self.cookies_file)
        if self.ffmpeg_location is not None and not isinstance(self.ffmpeg_location, Path):
            self.ffmpeg_location = Path(self.ffmpeg_location)

    @property
    def audio_dir(self) -> Path:
        return self.out_dir / "audio"

    @property
    def covers_dir(self) -> Path:
        return self.out_dir / "covers"

    # No hay `manifest_path` ni `catalog_path`: el contrato con Pulse dejó de
    # ser un JSON en disco y pasó a ser HTTP directo. Un snapshot de lo
    # publicado envejecía en cuanto alguien subía algo, y era la mitad de los
    # dos censos que se contradecían. Qué existe lo dice la API y solo la API.

    @property
    def drafts_path(self) -> Path:
        """Lo tecleado a mano sobre pistas que aún no se han subido.

        No es un censo de la biblioteca —eso lo lleva la API y solo la API—,
        sino el formulario a medio rellenar de la mesa de revisión, para que
        cerrar la app no obligue a volver a escribirlo todo.
        """
        return self.out_dir / "borradores.json"

    @property
    def temp_dir(self) -> Path:
        """Zona de trabajo: nada llega a `audio/` hasta estar completo."""
        return self.out_dir / ".parcial"

    def resolved_quality(self) -> str:
        return QUALITY_PRESETS.get(self.quality.lower(), self.quality)

    def ensure_dirs(self) -> None:
        for path in (self.out_dir, self.audio_dir, self.covers_dir, self.temp_dir):
            path.mkdir(parents=True, exist_ok=True)

    def validate(self) -> list[str]:
        problems: list[str] = []
        if self.concurrency < 1:
            problems.append("la concurrencia debe ser al menos 1")
        if self.concurrency > 4:
            problems.append(
                "más de 4 descargas simultáneas suele provocar limitación por parte "
                "del servidor y no acelera nada"
            )
        if self.quality.lower() not in QUALITY_PRESETS and not self.quality.isdigit():
            problems.append(f"calidad desconocida: {self.quality}")
        if self.cookies_file and not self.cookies_file.is_file():
            problems.append(f"no existe el archivo de cookies: {self.cookies_file}")
        return problems
