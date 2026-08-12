"""Ejecuta todas las suites. Ninguna toca la red."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITES = [
    "test_titles.py",
    "test_urls.py",
    "test_engine.py",
    "test_download.py",
    "test_metadata.py",
    "test_musicbrainz.py",
    "test_enrich.py",
    "test_catalog.py",
    "test_readiness.py",
    "test_recover.py",
    "test_publish.py",
    "test_rescatar.py",
    "test_discard.py",
    "test_integration.py",
    "test_ui.py",
]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    # PYTHONIOENCODING alcanza también a los subprocesos de cada suite.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    failed: list[str] = []
    for suite in SUITES:
        # flush obligado: si no, la cabecera sale después del subproceso.
        print(f"\n─── {suite} " + "─" * (60 - len(suite)), flush=True)
        result = subprocess.run([sys.executable, str(ROOT / suite)], env=env)
        if result.returncode != 0:
            failed.append(suite)

    print("\n" + "═" * 66)
    if failed:
        print(f"Suites con fallos: {', '.join(failed)}")
        return 1
    print(f"Las {len(SUITES)} suites pasan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
