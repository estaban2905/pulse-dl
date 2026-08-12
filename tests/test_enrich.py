"""Orquestación de las capas de metadata, con un cliente simulado. Sin red."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.enrich import apply_match, enrich
from pulse_dl.models import TrackRecord
from pulse_dl.musicbrainz import LookupUnavailable, Match


class FakeClient:
    """Cliente de mentira: devuelve lo que se le indique, sin tocar la red."""

    def __init__(self, result=None, *, raises=False) -> None:
        self.result = result
        self.raises = raises
        self.calls: list[tuple[str, str]] = []

    def search(self, artist, title):
        self.calls.append((artist, title))
        if self.raises:
            raise LookupUnavailable("red caída")
        return self.result

    def cover(self, match, destination):
        return None


MATCH = Match(artist="Radiohead", title="No Surprises", album="OK Computer",
              year=1997, release_id="r1", release_group_id="g1", score=100)


def _record(**kwargs) -> TrackRecord:
    base = dict(url="u", title="No Surprises", artist="Radiohead")
    base.update(kwargs)
    return TrackRecord(**base)


def test_gaps_are_filled_from_the_lookup() -> None:
    record = _record()
    client = FakeClient(MATCH)
    report = enrich([record], client=client)

    assert record.album == "OK Computer"
    assert record.year == 1997
    assert report.completed == 1
    assert client.calls == [("Radiohead", "No Surprises")]


def test_existing_data_is_never_overwritten() -> None:
    """Lo que dijo la plataforma es más específico que una búsqueda por nombre."""
    record = _record(album="Edición especial", year=2007)
    enrich([record], client=FakeClient(MATCH))

    assert record.album == "Edición especial"
    assert record.year == 2007


def test_complete_records_are_not_queried_at_all() -> None:
    record = _record(album="OK Computer", year=1997)
    client = FakeClient(MATCH)
    report = enrich([record], client=client)

    assert client.calls == [], "no hay que gastar una consulta si no falta nada"
    assert report.completed == 1


def test_missing_cover_alone_still_triggers_the_lookup() -> None:
    """Regresión: con álbum y año pero sin carátula, no se consultaba nunca.

    Las pistas que llegan con metadata de la plataforma se daban por completas
    y se quedaban sin portada para siempre.
    """
    import tempfile

    class ClienteConPortada(FakeClient):
        def cover(self, match, destination):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"imagen simulada")
            return destination

    with tempfile.TemporaryDirectory() as tmp:
        record = _record(album="OK Computer", year=1997)
        client = ClienteConPortada(MATCH)
        report = enrich([record], covers_dir=Path(tmp), client=client)

        assert client.calls, "debía consultarse solo para traer la portada"
        assert report.covers == 1
        assert record.cover_path is not None and record.cover_path.is_file()


def test_an_existing_cover_file_is_reused_without_querying() -> None:
    """Varias pistas del mismo disco comparten carátula: una sola descarga."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        covers = Path(tmp)
        (covers / 'ok-computer.jpg').write_bytes(b'ya estaba')

        record = _record(album="OK Computer", year=1997)
        client = FakeClient(MATCH)
        enrich([record], covers_dir=covers, client=client)

        assert client.calls == [], "la portada ya estaba en disco"
        assert record.cover_path == covers / 'ok-computer.jpg'


def test_without_covers_dir_nothing_extra_is_queried() -> None:
    record = _record(album="OK Computer", year=1997)
    client = FakeClient(MATCH)
    enrich([record], client=client)
    assert client.calls == []


def test_a_network_failure_is_not_reported_as_not_found() -> None:
    record = _record()
    report = enrich([record], client=FakeClient(raises=True))

    assert report.unavailable == 1
    assert report.not_found == 0, "un corte de red no prueba que el dato no exista"
    assert record.needs_review
    assert "no se pudo consultar" in " ".join(record.notes) or \
           "red caída" in " ".join(record.notes)


def test_no_match_is_flagged_for_review() -> None:
    record = _record()
    report = enrich([record], client=FakeClient(None))

    assert report.not_found == 1
    assert record.needs_review
    assert "sin coincidencia" in " ".join(record.notes)


def test_one_failure_does_not_stop_the_rest() -> None:
    class Flaky(FakeClient):
        def search(self, artist, title):
            self.calls.append((artist, title))
            if title == "Mala":
                raise LookupUnavailable("caída")
            return MATCH

    records = [_record(title="Buena 1"), _record(title="Mala"), _record(title="Buena 2")]
    report = enrich(records, client=Flaky())

    assert report.completed == 2
    assert report.unavailable == 1
    assert records[0].album == "OK Computer"
    assert records[2].album == "OK Computer"


def test_partial_result_is_counted_apart() -> None:
    sin_year = Match(artist="A", title="T", album="Un disco", year=None,
                     release_id=None, release_group_id=None, score=50)
    record = _record()
    report = enrich([record], client=FakeClient(sin_year))

    assert record.album == "Un disco"
    assert record.year is None
    assert report.partial == 1
    assert record.needs_review


def test_records_without_artist_are_skipped() -> None:
    record = _record(artist=None)
    client = FakeClient(MATCH)
    enrich([record], client=client)
    assert client.calls == [], "sin artista la búsqueda no tiene sentido"


def test_apply_match_reports_what_it_filled() -> None:
    assert apply_match(_record(), MATCH) == ["álbum", "año"]
    assert apply_match(_record(album="X", year=1), MATCH) == []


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
