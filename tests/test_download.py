"""Lógica de la descarga verificable sin red: nombres, colisiones y opciones."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.config import AudioFormat, OnDuplicate, Settings
from pulse_dl.download import _base_opts, _postprocessors, _resolve_collision, _target_name
from pulse_dl.models import TrackRecord


def _record(title: str, artist: str | None = None) -> TrackRecord:
    return TrackRecord(url="u", title=title, artist=artist)


def test_filename_uses_artist_and_title() -> None:
    assert _target_name(_record("No Surprises", "Radiohead"), "mp3") == \
        "Radiohead - No Surprises.mp3"


def test_filename_falls_back_to_title_alone() -> None:
    assert _target_name(_record("No Surprises"), "mp3") == "No Surprises.mp3"


def test_filename_strips_characters_windows_rejects() -> None:
    name = _target_name(_record("Song?: Part/Two", "AC/DC"), "mp3")
    for illegal in '<>:"/\\|?*':
        assert illegal not in name, f"quedó {illegal!r} en {name!r}"


def test_skip_policy_refuses_to_redownload() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        existing = Path(tmp) / "cancion.mp3"
        existing.write_bytes(b"x")
        assert _resolve_collision(existing, OnDuplicate.SKIP) is None


def test_overwrite_policy_reuses_the_same_path() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        existing = Path(tmp) / "cancion.mp3"
        existing.write_bytes(b"x")
        assert _resolve_collision(existing, OnDuplicate.OVERWRITE) == existing


def test_copy_policy_finds_the_next_free_name() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first = Path(tmp) / "cancion.mp3"
        first.write_bytes(b"x")
        second = _resolve_collision(first, OnDuplicate.COPY)
        assert second.name == "cancion (2).mp3"
        second.write_bytes(b"x")
        third = _resolve_collision(first, OnDuplicate.COPY)
        assert third.name == "cancion (3).mp3"


def test_free_name_is_used_as_is() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "nueva.mp3"
        assert _resolve_collision(target, OnDuplicate.SKIP) == target


def test_always_requests_the_best_audio_stream() -> None:
    opts = _base_opts(Settings())
    assert opts["format"] == "bestaudio/best", \
        "hay que pedir el mejor stream y degradar después, no al revés"


def test_playlists_are_off_unless_asked() -> None:
    assert _base_opts(Settings())["noplaylist"] is True
    assert _base_opts(Settings(expand_playlists=True))["noplaylist"] is False


def test_vbr_and_cbr_qualities_reach_ffmpeg_correctly() -> None:
    vbr = _postprocessors(Settings(quality="v2"))[0]
    assert vbr["key"] == "FFmpegExtractAudio"
    assert vbr["preferredcodec"] == "mp3"
    assert vbr["preferredquality"] == "2", "v2 debe traducirse a la escala VBR de ffmpeg"

    cbr = _postprocessors(Settings(quality="320"))[0]
    assert cbr["preferredquality"] == "320"


def test_original_format_skips_conversion_entirely() -> None:
    assert _postprocessors(Settings(audio_format=AudioFormat.ORIGINAL)) == []


def test_cookies_reach_ytdlp_when_provided() -> None:
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as handle:
        cookies = Path(handle.name)
    try:
        opts = _base_opts(Settings(cookies_file=cookies))
        assert opts["cookiefile"] == str(cookies)
    finally:
        cookies.unlink(missing_ok=True)


def test_settings_accept_plain_strings() -> None:
    """Regresión: Qt degrada los str-Enum a cadena y rompía la conversión."""
    settings = Settings(audio_format="mp3", on_duplicate="omitir", out_dir="C:/tmp")
    assert settings.audio_format is AudioFormat.MP3
    assert settings.on_duplicate is OnDuplicate.SKIP
    assert isinstance(settings.out_dir, Path)

    # El fallo se manifestaba aquí, con AttributeError sobre 'str'.
    assert _postprocessors(settings)[0]["preferredcodec"] == "mp3"
    assert _target_name(_record("T", "A"), settings.audio_format.value) == "A - T.mp3"


def test_original_as_string_still_skips_conversion() -> None:
    assert _postprocessors(Settings(audio_format="original")) == []


def test_browser_cookies_reach_ytdlp_as_a_tuple() -> None:
    """Es lo que desbloquea el «Sign in to confirm you're not a bot»."""
    opts = _base_opts(Settings(cookies_from_browser="firefox"))
    assert opts["cookiesfrombrowser"] == ("firefox",)
    assert "cookiesfrombrowser" not in _base_opts(Settings())


def test_error_messages_lose_the_colour_codes() -> None:
    from pulse_dl.download import clean_error

    crudo = "\x1b[0;31mERROR:\x1b[0m [youtube] abc: algo raro"
    assert clean_error(crudo) == "[youtube] abc: algo raro"
    assert "\x1b" not in clean_error(crudo)


def test_known_failures_explain_what_to_do() -> None:
    """El mensaje original describe el síntoma, no la solución."""
    from pulse_dl.download import clean_error

    casos = {
        "Could not copy Chrome cookie database": "Cierra el navegador",
        "Failed to decrypt with DPAPI": "Firefox",
        "Sign in to confirm you're not a bot": "Cookies de:",
        "Incomplete YouTube ID. URL looks truncated.": "incompleta",
        "Video unavailable": "no está disponible",
    }
    for crudo, esperado in casos.items():
        resultado = clean_error(crudo)
        assert "→" in resultado, crudo
        assert esperado in resultado, f"{crudo} -> {resultado}"


def test_unknown_errors_are_left_alone() -> None:
    from pulse_dl.download import clean_error

    assert clean_error("algo que no reconozco") == "algo que no reconozco"


def test_client_variants_cover_the_fallback_list() -> None:
    from pulse_dl.download import FALLBACK_CLIENTS, _client_variants

    variantes = _client_variants(Settings())
    assert len(variantes) == len(FALLBACK_CLIENTS)
    assert variantes[0][0] == "android", "android es el que funcionó en las pruebas"
    primero = variantes[0][1]["extractor_args"]["youtube"]["player_client"]
    assert primero == ["android"]


def test_a_pinned_client_overrides_the_list() -> None:
    from pulse_dl.download import _client_variants

    variantes = _client_variants(Settings(player_clients=("ios",)))
    assert [nombre for nombre, _ in variantes] == ["ios"]


def test_bot_check_triggers_another_client_but_a_dead_video_does_not() -> None:
    """Insistir con otro cliente sirve ante el bloqueo; ante un vídeo borrado, no."""
    from pulse_dl.download import _is_client_problem

    reintentables = [
        "Sign in to confirm you're not a bot",
        "The page needs to be reloaded.",
        "Requested format is not available",
        "Failed to extract any player response",
    ]
    for mensaje in reintentables:
        assert _is_client_problem(Exception(mensaje)), mensaje

    definitivos = [
        "Video unavailable",
        "This video is private",
        "Incomplete YouTube ID",
    ]
    for mensaje in definitivos:
        assert not _is_client_problem(Exception(mensaje)), mensaje


def test_settings_reject_absurd_concurrency() -> None:
    assert Settings(concurrency=0).validate()
    assert Settings(concurrency=12).validate()
    assert not Settings(concurrency=2).validate()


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
