"""Limpieza de títulos de vídeo y derivación de artista, título y slug.

El título que entrega la fuente viene cargado de ruido de plataforma
("(Official Music Video)", "[HD]", "Sub. Español"). Este módulo lo reduce a
artista + título aprovechables, sin destruir los paréntesis que sí forman
parte del nombre de la canción: "The Kill (Bury Me)" debe sobrevivir intacto.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Palabras que, por sí solas, no aportan nada al nombre de una canción.
# Un grupo entre paréntesis o corchetes se elimina solo si TODOS sus tokens
# están aquí; así "(Lyrics)" cae pero "(Bury Me)" o "(Live at Reading)" no.
_NOISE_WORDS = {
    "lyric", "lyrics", "lyricvideo", "letra", "letras",
    "sub", "subs", "subtitulado", "subtitulada", "subtitulos", "subtítulos",
    "subtitulada", "subtitles", "traducida", "traduccion", "traducción",
    "español", "espanol", "spanish", "english", "ingles", "inglés",
    "official", "oficial", "officiel",
    "video", "vídeo", "videoclip", "clip", "mv", "visualizer", "visualiser",
    "music", "musica", "música",
    "audio", "sound",
    "hd", "hq", "sd", "4k", "8k", "1080p", "720p", "480p", "full",
    "new", "nuevo",
    # conectores, para que "Lyrics & Sub Español" siga contando como ruido
    "con", "with", "y", "and", "e", "de", "en", "the", "a", "&", "+", "-", "/",
}

# Marcadores fuertes: su sola presencia justifica podar una cola sin paréntesis
# ("Something About Us Sub Español"). Sin esto no tocamos texto desnudo, para
# no morder títulos legítimos.
_STRONG_NOISE = {
    "lyric", "lyrics", "letra", "letras",
    "sub", "subs", "subtitulado", "subtitulada", "subtitulos", "subtítulos",
    "subtitles", "traducida", "traduccion", "traducción",
    "official", "oficial", "videoclip", "visualizer", "visualiser",
    "hd", "hq", "4k", "8k", "1080p", "720p", "480p",
}

# Sufijos que suele añadir el canal y que no son parte del título.
_CHANNEL_SUFFIXES = re.compile(
    r"\s*[|·•]\s*[^|·•]{0,40}$"
)

_BRACKET_GROUP = re.compile(r"[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")

# Guiones que separan artista de título: ASCII, en dash, em dash, minus.
_ARTIST_SPLIT = re.compile(r"\s+[-–—−]\s+")

_WINDOWS_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def _tokens(text: str) -> list[str]:
    """Trocea en palabras comparables: sin acentos, sin puntuación, minúsculas."""
    stripped = _strip_accents(text).lower()
    return [t for t in re.split(r"[^\w&+/-]+", stripped) if t]


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _normalise_word(word: str) -> str:
    return _strip_accents(word).lower().strip(".,;:!¡?¿'\"")


def _is_noise_group(content: str) -> bool:
    """True si el contenido de un paréntesis es puro ruido de plataforma."""
    words = [_normalise_word(w) for w in _tokens(content)]
    words = [w for w in words if w]
    if not words:
        return True
    normalised_noise = {_normalise_word(w) for w in _NOISE_WORDS}
    return all(w in normalised_noise for w in words)


def _drop_noise_groups(title: str) -> str:
    """Elimina los grupos entre paréntesis/corchetes que sean ruido."""

    def replace(match: re.Match[str]) -> str:
        return "" if _is_noise_group(match.group(1)) else match.group(0)

    previous = None
    current = title
    # En bucle porque un grupo puede quedar anidado tras la primera pasada.
    while previous != current:
        previous = current
        current = _BRACKET_GROUP.sub(replace, current)
    return current


def _drop_trailing_noise(title: str) -> str:
    """Poda una cola de ruido sin paréntesis: "... Sub Español"."""
    words = title.split()
    normalised_noise = {_normalise_word(w) for w in _NOISE_WORDS}
    normalised_strong = {_normalise_word(w) for w in _STRONG_NOISE}

    cut = len(words)
    index = len(words) - 1
    while index >= 0:
        word = _normalise_word(words[index])
        if word and word in normalised_noise:
            cut = index
            index -= 1
            continue
        break

    tail = [_normalise_word(w) for w in words[cut:]]
    # Solo podamos si la cola contiene un marcador fuerte; de lo contrario
    # arriesgamos comerte un título que acabe en "Video" o "Audio".
    if any(w in normalised_strong for w in tail):
        return " ".join(words[:cut])
    return title


def _tidy_spacing(text: str) -> str:
    text = text.replace("_", " ")
    text = re.sub(r"\s+", " ", text)
    text = text.strip(" \t-–—·|,;")
    # Un punto suelto suele ser el resto de podar un paréntesis final; los
    # puntos suspensivos, en cambio, sí pertenecen al título ("Hello...").
    text = re.sub(r"(?<!\.)\.\s*$", "", text)
    return text.strip(" \t-–—·|,;")


@dataclass(frozen=True)
class ParsedTitle:
    """Resultado de interpretar el título crudo de una fuente."""

    artist: str | None
    title: str
    slug: str
    raw: str
    needs_review: bool
    notes: tuple[str, ...]


def clean_title(raw: str) -> str:
    """Devuelve el título sin ruido de plataforma, conservando lo sustantivo."""
    text = _tidy_spacing(raw)
    text = _CHANNEL_SUFFIXES.sub("", text)
    text = _drop_noise_groups(text)
    text = _tidy_spacing(text)
    text = _drop_trailing_noise(text)
    return _tidy_spacing(text)


def simplify_for_lookup(title: str) -> str:
    """El título sin sus paréntesis finales, para buscarlo en un catálogo.

    «No Surprises (Remastered)» se cataloga como «No Surprises»; lo mismo pasa
    con las versiones de single, las reediciones y los directos que llevan el
    recinto en el nombre. Podar aquí no toca el título que se guarda: solo
    permite un segundo intento cuando el literal no encuentra nada.

    Se quita únicamente lo que va **al final**, y nunca se devuelve vacío:
    «(I Can't Get No) Satisfaction» conserva su paréntesis inicial, y una
    canción que se llame solo «(Reprise)» se deja como está.
    """
    podado = title.strip()
    while True:
        nuevo = re.sub(r"\s*[\(\[\{][^\(\)\[\]\{\}]*[\)\]\}]\s*$", "", podado).strip()
        if nuevo == podado or not nuevo:
            break
        podado = nuevo
    # Colas sueltas tras podar: «Somebody Else - » se queda sin el guion.
    podado = podado.rstrip(" -–—·|,").strip()
    return podado or title


def slugify(text: str, *, fallback: str = "pista") -> str:
    """Slug ASCII apto para nombre de archivo y para clave de catálogo."""
    ascii_text = _strip_accents(text).lower()
    ascii_text = ascii_text.replace("&", " and ")
    ascii_text = re.sub(r"[^a-z0-9]+", "-", ascii_text)
    ascii_text = ascii_text.strip("-")
    if not ascii_text:
        return fallback
    if ascii_text in _WINDOWS_RESERVED:
        ascii_text = f"{ascii_text}-audio"
    return ascii_text[:120].strip("-")


def safe_filename(name: str) -> str:
    """Nombre de archivo válido en Windows, macOS y Linux."""
    cleaned = _WINDOWS_ILLEGAL.sub("", name)
    cleaned = cleaned.strip(" .")
    if not cleaned:
        return "pista"
    stem = cleaned.split(".")[0].lower()
    if stem in _WINDOWS_RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:180]


def parse_title(raw: str, *, uploader: str | None = None) -> ParsedTitle:
    """Interpreta el título crudo y separa artista de canción.

    Cuando no hay un guion que separe ambas partes caemos al nombre del canal,
    que rara vez es el artista real; en ese caso marcamos la entrada para que
    pase por la mesa de revisión antes de exportarse.
    """
    notes: list[str] = []
    cleaned = clean_title(raw)
    if not cleaned:
        cleaned = _tidy_spacing(raw) or raw

    parts = _ARTIST_SPLIT.split(cleaned, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        artist = _tidy_spacing(parts[0])
        title = _tidy_spacing(parts[1])
        needs_review = False
    else:
        artist = _tidy_spacing(uploader) if uploader else None
        title = cleaned
        needs_review = True
        if artist:
            notes.append("artista tomado del canal, sin verificar")
        else:
            notes.append("no se pudo determinar el artista")

    if not title:
        title = cleaned or raw
        needs_review = True
        notes.append("título vacío tras la limpieza")

    return ParsedTitle(
        artist=artist or None,
        title=title,
        slug=slugify(title),
        raw=raw,
        needs_review=needs_review,
        notes=tuple(notes),
    )
