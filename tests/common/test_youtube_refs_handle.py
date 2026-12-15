"""``normalise_handle``: the shape of a stored channel @handle (#468). Pure."""

from __future__ import annotations

import pytest

from common.youtube_refs import normalise_handle


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("@BusinessWithBrian", "@BusinessWithBrian"),  # case kept
        (" @abc ", "@abc"),
        ("\t@abc\n", "@abc"),
        ("@a\x00bc", "@abc"),
        ("@Dr.Mike", "@Dr.Mike"),
        ("@jo-ann", "@jo-ann"),
        ("@foo_bar", "@foo_bar"),
        ("@Ünïcode", "@Ünïcode"),
        ("@ютуб", "@ютуб"),
        ("@x", "@x"),
        ("@" + "x" * 60, "@" + "x" * 60),
    ],
)
def test_a_valid_handle_is_kept_as_youtube_wrote_it(value: str, expected: str) -> None:
    assert normalise_handle(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        42,
        [],
        b"@abc",
        "",
        "   ",
        "@",
        "abc",
        "UCyqlbzLoYtpqDXwRI9Yh5LA",
        "@a b",
        "@a<b",
        "@a>b",
        "@a&b",
        "@a%41",
        "@a/b",
        "@" + "x" * 61,
        "@\x07x",
        "@a\x01b",
        "@@abc",
        "@abc\nxyz",
    ],
)
def test_anything_else_is_unknown(value: object) -> None:
    assert normalise_handle(value) is None
