"""Consulta de álbum, año y portada en MusicBrainz y Cover Art Archive.

Fuente autoritativa, gratuita y sin clave de API. Todo lo que devuelve es
trazable a un identificador (MBID), así que un dato dudoso siempre se puede
auditar después; esa es la razón de preferirla a cualquier estimación.

El módulo separa a propósito dos cosas:

- `choose_release`, que decide cuál de los lanzamientos candidatos es el que
  interesa. Es lógica pura y está cubierta por pruebas sin red.
- `Client`, que solo habla HTTP.

MusicBrainz exige un User-Agent identificable y limita a una petición por
segundo; incumplirlo hace que bloqueen la IP.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .titles import simplify_for_lookup

API = "https://musicbrainz.org/ws/2"
COVER_API = "https://coverartarchive.org"
USER_AGENT = f"pulse-dl/{__version__} ( https://github.com/local/pulse-dl )"

# Un segundo entre peticiones es el límite publicado por MusicBrainz.
_MIN_INTERVAL = 1.0

# Tipos secundarios que casi nunca son la edición que se busca al catalogar.
_PENALISED = {
    "compilation": 40,
    "live": 60,
    "remix": 50,
    "dj-mix": 60,
    "mixtape/street": 30,
    "demo": 30,
    "soundtrack": 20,
    "interview": 90,
}


class LookupUnavailable(RuntimeError):
    """La consulta no pudo completarse. No significa que el dato no exista."""


@dataclass(frozen=True)
class Match:
    """Un lanzamiento concreto encontrado en MusicBrainz."""

    artist: str
    title: str
    album: str | None
    year: int | None
    release_id: str | None
    release_group_id: str | None
    score: int

    def to_dict(self) -> dict:
        return {
            "artist": self.artist,
            "title": self.title,
            "album": self.album,
            "year": self.year,
            "releaseId": self.release_id,
            "releaseGroupId": self.release_group_id,
            "score": self.score,
        }


def _year_of(date: str | None) -> int | None:
    if not date:
        return None
    match = re.match(r"(\d{4})", str(date))
    if not match:
        return None
    year = int(match.group(1))
    return year if 1900 <= year <= 2100 else None


def credited_artist(entity: dict) -> str | None:
    """Nombre acreditado en un lanzamiento o grabación."""
    credits = entity.get("artist-credit") or []
    if not credits:
        return None
    first = credits[0]
    return (first.get("artist") or {}).get("name") or first.get("name")


def _comparable(name: str | None) -> str:
    if not name:
        return ""
    decomposed = unicodedata.normalize("NFKD", name.lower())
    return "".join(c for c in decomposed if c.isalnum())


def _release_penalty(release: dict, expected_artist: str | None = None) -> int:
    """Cuánto se aleja este lanzamiento del álbum de estudio original."""
    group = release.get("release-group") or {}
    penalty = 0

    primary = (group.get("primary-type") or "").lower()
    if primary == "album":
        penalty += 0
    elif primary == "ep":
        penalty += 15
    elif primary == "single":
        penalty += 25
    else:
        penalty += 35

    for secondary in group.get("secondary-types") or []:
        penalty += _PENALISED.get(str(secondary).lower(), 25)

    # Si el disco se acredita a otro nombre, es un recopilatorio de varios
    # artistas aunque nadie lo haya etiquetado como tal. Es la señal que
    # distingue «OK Computer» de un sampler que incluye la misma canción.
    if expected_artist:
        release_artist = credited_artist(release) or credited_artist(group)
        if release_artist and _comparable(release_artist) != _comparable(expected_artist):
            penalty += 70

    # Promos, bootlegs y pseudo-lanzamientos no son la edición de referencia.
    status = (release.get("status") or "").lower()
    if status and status != "official":
        penalty += 45

    if not _year_of(group.get("first-release-date") or release.get("date")):
        penalty += 10
    return penalty


def choose_release(recordings: list[dict]) -> tuple[dict, dict] | None:
    """Elige la mejor pareja (grabación, lanzamiento) entre las candidatas.

    Prefiere el álbum de estudio original: penaliza recopilatorios, directos y
    singles, y ante empate se queda con la edición más antigua, que suele ser la
    original y no una reedición.
    """
    best: tuple[int, int, dict, dict] | None = None

    for recording in recordings:
        base_score = int(recording.get("score") or 0)
        expected = credited_artist(recording)
        for release in recording.get("releases") or []:
            penalty = _release_penalty(release, expected)
            group = release.get("release-group") or {}
            year = _year_of(group.get("first-release-date") or release.get("date")) or 9999
            rank = base_score - penalty
            candidate = (-rank, year, recording, release)
            if best is None or candidate[:2] < best[:2]:
                best = candidate

    if best is None:
        return None
    return best[2], best[3]


def earliest_year_of_group(recordings: list[dict], group_id: str | None) -> int | None:
    """Año más antiguo visto para un grupo de lanzamiento.

    La fecha de un lanzamiento concreto puede ser la de una reedición: «OK
    Computer» aparecía como 2009. El año del disco es el de su edición más
    temprana, y suele estar en otra de las respuestas ya descargadas.
    """
    if not group_id:
        return None
    years = []
    for recording in recordings:
        for release in recording.get("releases") or []:
            group = release.get("release-group") or {}
            if group.get("id") != group_id:
                continue
            year = _year_of(group.get("first-release-date")) or _year_of(release.get("date"))
            if year:
                years.append(year)
    return min(years) if years else None


def match_from(recording: dict, release: dict, *, all_recordings: list[dict] | None = None) -> Match:
    """Traduce la respuesta cruda de la API a nuestra ficha."""
    artist = credited_artist(recording) or ""

    group = release.get("release-group") or {}
    year = _year_of(group.get("first-release-date") or release.get("date"))
    earliest = earliest_year_of_group(all_recordings or [], group.get("id"))
    if earliest and (year is None or earliest < year):
        year = earliest

    return Match(
        artist=artist,
        title=recording.get("title") or "",
        album=release.get("title") or group.get("title"),
        year=year,
        release_id=release.get("id"),
        release_group_id=group.get("id"),
        score=int(recording.get("score") or 0),
    )


class Client:
    """Cliente HTTP con el límite de peticiones que exige MusicBrainz."""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout
        self._lock = threading.Lock()
        self._last_call = 0.0

    def _throttle(self) -> None:
        with self._lock:
            elapsed = time.monotonic() - self._last_call
            if elapsed < _MIN_INTERVAL:
                time.sleep(_MIN_INTERVAL - elapsed)
            self._last_call = time.monotonic()

    def _get(self, url: str, *, attempts: int = 3) -> bytes | None:
        """Descarga con reintentos.

        Devolver None ante un corte de red haría que un fallo temporal
        pareciera «esta canción no existe», y el dato se daría por perdido sin
        que nadie se enterara. Un 404 sí es una ausencia real y devuelve None;
        cualquier otro fallo se reintenta y, si persiste, se lanza.
        """
        last_error: Exception | None = None

        for attempt in range(attempts):
            self._throttle()
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return None
                # 503 es como MusicBrainz señala que vamos demasiado rápido.
                last_error = error
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                last_error = error

            if attempt < attempts - 1:
                time.sleep(_MIN_INTERVAL * (attempt + 2))

        raise LookupUnavailable(f"no se pudo consultar MusicBrainz: {last_error}")

    # Con pocos candidatos, la edición correcta puede quedar simplemente fuera
    # de la lista: «OK Computer» no aparecía entre los 8 primeros resultados de
    # «No Surprises», copados por directos y recopilatorios.
    def search(self, artist: str, title: str, *, limit: int = 25) -> Match | None:
        """Busca una canción y devuelve el mejor lanzamiento, o None.

        Si el título completo no da nada, se reintenta sin los paréntesis
        finales. MusicBrainz cataloga la grabación como «No Surprises», no como
        «No Surprises (Remastered)», así que buscar literalmente lo que dice
        YouTube fallaba en todas las reediciones, versiones de single y directos
        con el recinto en el nombre.

        El título de la ficha no se toca: solo se busca con otro más simple.
        """
        if not artist or not title:
            return None

        encontrado = self._search_exact(artist, title, limit)
        if encontrado is not None:
            return encontrado

        simplificado = simplify_for_lookup(title)
        if simplificado and simplificado != title:
            return self._search_exact(artist, simplificado, limit)
        return None

    def _search_exact(self, artist: str, title: str, limit: int) -> Match | None:
        query = f'recording:"{_escape(title)}" AND artist:"{_escape(artist)}"'
        url = (
            f"{API}/recording?query={urllib.parse.quote(query)}"
            f"&fmt=json&limit={limit}"
        )
        raw = self._get(url)
        if raw is None:
            return None

        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None

        recordings = data.get("recordings") or []
        chosen = choose_release(recordings)
        if chosen is None:
            return None
        return match_from(*chosen, all_recordings=recordings)

    def cover(self, match: Match, destination: Path) -> Path | None:
        """Descarga la portada. Prefiere la del grupo, que cubre todas las ediciones."""
        candidates = []
        if match.release_group_id:
            candidates.append(f"{COVER_API}/release-group/{match.release_group_id}/front-500")
        if match.release_id:
            candidates.append(f"{COVER_API}/release/{match.release_id}/front-500")

        for url in candidates:
            # La portada es opcional: si no se puede traer, la pista sigue
            # siendo válida y no tiene sentido tumbar el proceso por ella.
            try:
                raw = self._get(url, attempts=2)
            except LookupUnavailable:
                continue
            if raw and len(raw) > 1024:  # una respuesta de error no es una imagen
                destination.parent.mkdir(parents=True, exist_ok=True)
                temporary = destination.with_suffix(destination.suffix + ".tmp")
                temporary.write_bytes(raw)
                temporary.replace(destination)
                return destination
        return None


def _escape(text: str) -> str:
    """Neutraliza los caracteres con significado en la sintaxis Lucene."""
    return re.sub(r'([+\-!(){}\[\]^"~*?:\\/])', r"\\\1", text)
