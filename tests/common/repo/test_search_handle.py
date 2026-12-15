"""``search_transcripts`` and the channel ``@handle`` (issue #468).

Needs Postgres. A handful of channels and videos per test, seeded through the same
helpers as ``test_search.py``.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import psycopg
import pytest

from common.repo.search import SearchHit, Span
from tests.common.repo.test_search import (
    CH,
    _full,
    _ids,
    _named,
    _search,
    _video,
)

pytestmark = pytest.mark.integration

OTHER = "UC" + "q" * 22
THIRD = "UC" + "r" * 22


def _handle(conn: psycopg.Connection[Any], channel_id: str, handle: str | None) -> None:
    conn.execute("UPDATE channels SET handle = %s WHERE channel_id = %s", (handle, channel_id))


def _bwb(conn: psycopg.Connection[Any], video_id: str = "hdl00000001") -> None:
    _named(conn, CH, "BWB - Business With Brian")
    _handle(conn, CH, "@BusinessWithBrian")
    _full(conn, video_id)


def _comparable(hits: tuple[SearchHit, ...]) -> list[SearchHit]:
    return list(hits)


# --- how @name and name tokenise ---------------------------------------------------


def test_the_at_sign_carries_no_meaning_in_a_query(conn: psycopg.Connection[Any]) -> None:
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, "@veritasium")
    _full(conn, "hdl00000002")

    bare = _search(conn, "veritasium").results
    at = _search(conn, "@veritasium").results
    double = _search(conn, "@@veritasium").results

    assert _ids(_search(conn, "veritasium")) == ["hdl00000002"]
    assert _comparable(bare) == _comparable(at) == _comparable(double)


def test_a_query_of_only_an_at_sign_returns_nothing(conn: psycopg.Connection[Any]) -> None:
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, "@veritasium")
    _full(conn, "hdl00000003")

    assert _search(conn, "@").results == ()


def test_the_whole_handle_finds_the_channel_but_split_words_find_it_only_by_the_name(
    conn: psycopg.Connection[Any],
) -> None:
    _bwb(conn)

    [by_handle] = _search(conn, "@BusinessWithBrian").results
    [by_name] = _search(conn, "business brian").results

    assert by_handle.video_id == by_name.video_id == "hdl00000001"
    assert by_handle.channel_handle_match is not None
    assert by_name.channel_handle_match is None  # the name matched, the handle did not
    assert by_name.matched_in == ("channel",)
    assert by_name.channel_match == (
        Span("BWB - ", False),
        Span("Business", True),
        Span(" With ", False),
        Span("Brian", True),
    )


# --- what a handle hit looks like -----------------------------------------------------


def test_a_handle_only_hit_is_a_channel_hit_with_the_marked_handle_and_the_plain_name(
    conn: psycopg.Connection[Any],
) -> None:
    _bwb(conn)

    [hit] = _search(conn, "businesswithbrian").results

    assert hit.matched_in == ("channel",)
    assert hit.excerpts == ()
    assert hit.channel_match == (Span("BWB - Business With Brian", False),)
    assert hit.channel_handle_match == (Span("@", False), Span("BusinessWithBrian", True))
    assert hit.channel_title == "BWB - Business With Brian"


def test_a_name_only_hit_has_no_handle_match_even_though_the_channel_has_a_handle(
    conn: psycopg.Connection[Any],
) -> None:
    _bwb(conn)

    [hit] = _search(conn, "bwb").results

    assert hit.matched_in == ("channel",)
    assert hit.channel_match is not None
    assert hit.channel_handle_match is None


def test_a_hit_on_both_marks_the_name_and_the_handle(conn: psycopg.Connection[Any]) -> None:
    _named(conn, CH, "Veritasium")
    _handle(conn, CH, "@veritasium")
    _full(conn, "hdl00000004")

    [hit] = _search(conn, "veritasium").results

    assert hit.matched_in == ("channel",)
    assert hit.channel_match == (Span("Veritasium", True),)
    assert hit.channel_handle_match == (Span("@", False), Span("veritasium", True))


def test_the_handle_field_is_set_exactly_when_the_handle_has_a_query_word(
    conn: psycopg.Connection[Any],
) -> None:
    _named(conn, CH, "Zebra Club")
    _handle(conn, CH, "@zebraland")
    _named(conn, OTHER, "Plain Club")
    _handle(conn, OTHER, "@zebra")
    _named(conn, THIRD, "Zebra Fans")  # no handle at all
    _full(conn, "hdl0000000a")
    _video(conn, "hdl0000000b", channel_id=OTHER)
    _video(conn, "hdl0000000c", channel_id=THIRD)
    _full(conn, "hdl0000000d", title="zebra")  # title hit: channel Zebra Club

    page = _search(conn, "zebra")

    assert len(page.results) == 4
    for hit in page.results:
        assert (hit.channel_match is not None) == ("channel" in hit.matched_in)
        handle = {"hdl0000000a": None, "hdl0000000b": "@zebra", "hdl0000000d": None}.get(
            hit.video_id, "-"
        )
        if handle == "@zebra":
            assert hit.channel_handle_match == (Span("@", False), Span("zebra", True))
        else:
            assert hit.channel_handle_match is None  # "@zebraland" is another lexeme


def test_a_hit_with_no_channel_or_no_handle_has_no_handle_match(
    conn: psycopg.Connection[Any],
) -> None:
    _named(conn, CH, "Acme Labs")
    _full(conn, "hdl00000005")

    [hit] = _search(conn, "acme").results

    assert hit.channel_match is not None
    assert hit.channel_handle_match is None


# --- separators and stop words ------------------------------------------------------


@pytest.mark.parametrize(
    ("handle", "found", "missed"),
    [
        ("@Dr.Mike", ["dr.mike", "@Dr.Mike"], ["dr"]),
        ("@jo-ann", ["jo", "ann", "jo-ann"], []),
        ("@foo_bar", ["foo", "bar"], []),
    ],
)
def test_separators_inside_a_handle_split_or_hold_as_documented(
    conn: psycopg.Connection[Any], handle: str, found: list[str], missed: list[str]
) -> None:
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, handle)
    _full(conn, "hdl00000006")

    for query in found:
        [hit] = _search(conn, query).results
        assert hit.channel_handle_match is not None, query
        assert "".join(s.text for s in hit.channel_handle_match) == handle
        assert any(s.match for s in hit.channel_handle_match), query
    for query in missed:
        assert _search(conn, query).results == (), query


def test_a_stop_word_only_handle_is_never_found(conn: psycopg.Connection[Any]) -> None:
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, "@the")
    _full(conn, "hdl00000007")

    assert _search(conn, "the").results == ()
    assert _search(conn, "@the").results == ()
    assert _ids(_search(conn, "plain")) == ["hdl00000007"]  # indexing it broke nothing


def test_the_spans_of_a_handle_rejoin_to_the_exact_stored_handle(
    conn: psycopg.Connection[Any],
) -> None:
    handle = "@Zebra-foo_bar"
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, handle)
    _full(conn, "hdl00000008")

    [hit] = _search(conn, "foo").results

    assert hit.channel_handle_match is not None
    assert "".join(s.text for s in hit.channel_handle_match) == handle
    assert [s.text for s in hit.channel_handle_match if s.match] == ["foo"]


# --- custom name, no channel, ranking ------------------------------------------------


def test_a_custom_name_hides_the_youtube_title_but_not_the_handle(
    conn: psycopg.Connection[Any],
) -> None:
    _named(conn, CH, "Acme Labs", custom="Globex")
    _handle(conn, CH, "@acmeofficial")
    _full(conn, "hdl00000009")

    assert _ids(_search(conn, "acme")) == []  # the YouTube title is hidden
    assert _ids(_search(conn, "globex")) == ["hdl00000009"]
    [hit] = _search(conn, "acmeofficial").results
    assert hit.channel_match == (Span("Globex", False),)
    assert hit.channel_handle_match is not None


def test_a_video_without_a_channel_and_a_null_handle_behave_as_before(
    conn: psycopg.Connection[Any],
) -> None:
    _named(conn, CH, "Acme Labs")
    _handle(conn, CH, None)
    _full(conn, "hdl0000000e")
    conn.execute("UPDATE videos SET channel_id = NULL WHERE video_id = 'hdl0000000e'")
    _full(conn, "hdl0000000f")

    assert _ids(_search(conn, "acme")) == ["hdl0000000f"]
    assert _search(conn, "acme").results[0].channel_handle_match is None


def test_a_title_hit_ranks_above_a_handle_hit_above_a_transcript_only_hit(
    conn: psycopg.Connection[Any],
) -> None:
    _named(conn, CH, "Plain Club")
    _handle(conn, CH, "@zebra")
    _named(conn, OTHER, "Other Club")
    _full(conn, "rk_handle_")  # channel CH: handle hit (B)
    _video(conn, "rk_title__", channel_id=OTHER, title="zebra")
    _full(conn, "rk_transcr", transcript="plain zebra words")
    conn.execute("UPDATE videos SET channel_id = %s WHERE video_id = 'rk_transcr'", (OTHER,))

    assert _ids(_search(conn, "zebra")) == ["rk_title__", "rk_handle_", "rk_transcr"]


def test_equal_ranks_keep_the_published_then_video_id_order(
    conn: psycopg.Connection[Any],
) -> None:
    from datetime import UTC, datetime

    _named(conn, CH, "Plain Club")
    _handle(conn, CH, "@zebra")
    for vid, day in (("tie00000002", 1), ("tie00000001", 1), ("tie00000003", 2)):
        _video(conn, vid, published=datetime(2026, 1, day, tzinfo=UTC))

    assert _ids(_search(conn, "zebra")) == ["tie00000003", "tie00000001", "tie00000002"]


def test_the_hit_dataclass_defaults_the_new_field_to_none() -> None:
    hit = SearchHit("v", None, None, None, None, None, None, None, (), ())

    assert hit.channel_handle_match is None
    assert replace(hit, channel_handle_match=(Span("@a", True),)).channel_handle_match
