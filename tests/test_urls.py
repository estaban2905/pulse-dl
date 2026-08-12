"""Distinguir una lista de un vídeo copiado desde dentro de una."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_a_playlist_url_is_told_apart_from_a_video_inside_one() -> None:
    """Lo que hace seguro expandir sin preguntar.

    Una URL de YouTube arrastra a menudo el `list=` de donde se copió. Tratarla
    como lista bajaría el álbum entero cuando solo se pedía una canción.
    """
    from pulse_dl.urls import is_playlist

    assert is_playlist("https://music.youtube.com/playlist?list=OLAK5uy_m3gQfN6")
    assert is_playlist("https://www.youtube.com/playlist?list=PLabc")
    assert not is_playlist("https://www.youtube.com/watch?v=abc&list=PLxyz")
    assert not is_playlist("https://music.youtube.com/watch?v=oHVVoe2Vj8s")
    assert not is_playlist("https://example.com/algo?list=x")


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
