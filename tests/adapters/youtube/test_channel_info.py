"""Channel info adapter (issue #446): avatar from the channel tab, count from the uploads.

Fixtures under fixtures/channel_info/ are trimmed real yt-dlp output (recorded
2026-12-11 for UCbta0n8i6Rljh0obO7HzG9A). yt-dlp itself never runs.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

import pytest

from adapters.youtube.channel_info import YouTubeChannelInfo, avatar_url
from common.errors import ToolFailureError
from common.models import ChannelInfoSource, ChannelLogo
from tests.adapters.youtube.fakes import FakeRunner, completed

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "channel_info"
CHANNEL = "UCbta0n8i6Rljh0obO7HzG9A"
AVATAR = "https://yt3.googleusercontent.com/ytc/AIdro_m09H4lK0mGGXyr54Z7aWUbHhT5pNacliyFSgZm3QMvulht"
LOGO = ChannelLogo(b"\xff\xd8\xff", "image/jpeg")


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.json").read_text(encoding="utf-8")


def tab(thumbnails: Any) -> str:
    return json.dumps({"id": CHANNEL, "thumbnails": thumbnails})


def adapter(runner: FakeRunner, fetched: list[str] | None = None, logo: Any = LOGO) -> Any:
    def fetch_logo(url: str) -> ChannelLogo | None:
        if fetched is not None:
            fetched.append(url)
        if isinstance(logo, BaseException):
            raise logo
        return logo  # type: ignore[no-any-return]

    return YouTubeChannelInfo(runner=runner, logo_fetcher=fetch_logo)


def test_the_recorded_channel_tab_and_uploads_give_a_logo_and_the_real_count() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))
    fetched: list[str] = []

    info = adapter(runner, fetched).fetch(CHANNEL)

    assert info.video_count == 455
    assert info.logo == LOGO
    assert fetched == [f"{AVATAR}=s176"]  # the size is rewritten from =s0


def test_the_two_calls_are_the_channel_tab_then_the_uploads_playlist_with_a_45s_cap() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))

    adapter(runner).fetch(CHANNEL)

    (tab_argv, tab_timeout), (up_argv, up_timeout) = runner.calls
    assert tab_argv[:3] == [sys.executable, "-m", "yt_dlp"]
    assert tab_argv[-1] == f"https://www.youtube.com/channel/{CHANNEL}"
    assert "--playlist-items" in tab_argv
    assert up_argv[-1] == f"https://www.youtube.com/playlist?list=UU{CHANNEL[2:]}"
    assert max(tab_timeout, up_timeout) <= 45


def test_the_adapter_satisfies_the_port() -> None:
    source: ChannelInfoSource = YouTubeChannelInfo()
    assert source is not None


@pytest.mark.parametrize(
    "info",
    [
        [],  # not a dict
        "x",
        {},
        {"thumbnails": "nope"},
        {"thumbnails": [{"id": "banner_uncropped", "url": f"{AVATAR}=s0"}]},  # no avatar entry
        {"thumbnails": [{"id": "avatar_uncropped"}]},  # no url
        {"thumbnails": [{"id": "avatar_uncropped", "url": 5}]},  # non-string
        {"thumbnails": [{"id": "avatar_uncropped", "url": "http://x.test/a=s0"}]},  # not https
        {"thumbnails": [{"id": "avatar_uncropped", "url": f"{AVATAR}"}]},  # no =s<digits>
        {"thumbnails": [{"id": "avatar_uncropped", "url": f"{AVATAR}=s0-rj"}]},  # not trailing
        {"thumbnails": ["junk", None, 3]},
    ],
)
def test_an_avatar_that_does_not_validate_is_unknown(info: Any) -> None:
    assert avatar_url(info) is None


def test_the_avatar_size_is_rewritten_only_at_the_end() -> None:
    url = f"{AVATAR}=s900"
    assert avatar_url({"thumbnails": [{"id": "avatar_uncropped", "url": url}]}) == f"{AVATAR}=s176"


@pytest.mark.parametrize("count", [None, True, -1, "455", 4.5])
def test_a_count_that_is_not_a_non_negative_int_is_unknown_and_the_logo_survives(
    count: Any,
) -> None:
    uploads = json.dumps({"id": f"UU{CHANNEL[2:]}", "playlist_count": count, "entries": []})
    runner = FakeRunner(completed(fixture("channel_tab")), completed(uploads))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (None, LOGO)


def test_a_count_of_zero_is_kept() -> None:
    uploads = json.dumps({"id": f"UU{CHANNEL[2:]}", "playlist_count": 0, "entries": []})
    runner = FakeRunner(completed(fixture("channel_tab")), completed(uploads))

    assert adapter(runner).fetch(CHANNEL).video_count == 0


def test_removed_uploads_are_an_unknown_count_never_zero() -> None:
    runner = FakeRunner(
        completed(fixture("channel_tab")),
        completed(stderr="ERROR: [youtube:tab] x: The playlist does not exist.", returncode=1),
    )

    info = adapter(runner).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (None, LOGO)


def test_a_failing_avatar_call_still_returns_the_count() -> None:
    runner = FakeRunner(
        completed(stderr="ERROR: boom", returncode=1), completed(fixture("uploads"))
    )

    info = adapter(runner).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (455, None)


def test_a_channel_tab_that_is_not_json_still_returns_the_count() -> None:
    runner = FakeRunner(completed("not json"), completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (455, None)


def test_a_non_dict_channel_tab_still_returns_the_count() -> None:
    runner = FakeRunner(completed("[1, 2]"), completed(fixture("uploads")))

    assert adapter(runner).fetch(CHANNEL).video_count == 455


def test_a_failing_logo_fetch_still_returns_the_count() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))

    info = adapter(runner, logo=ToolFailureError("x")).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (455, None)


def test_a_refused_logo_still_returns_the_count() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))

    info = adapter(runner, logo=None).fetch(CHANNEL)

    assert (info.video_count, info.logo) == (455, None)


def test_a_bad_channel_id_is_rejected_before_any_call() -> None:
    runner = FakeRunner()

    with pytest.raises(ValueError):
        adapter(runner).fetch("not-a-channel")

    assert runner.calls == []


# --- the channel name from the same tab response (#456) ---


def tab_with(**fields: Any) -> str:
    return json.dumps({"id": CHANNEL, "thumbnails": [], **fields})


def test_the_recorded_channel_tab_gives_the_recorded_name_not_the_suffixed_title() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert info.title == "Joseph Carlson"  # the tab's own "title" is "Joseph Carlson - Videos"
    assert len(runner.calls) == 2  # the name needs no third call


@pytest.mark.parametrize(
    "fields",
    [
        {},  # missing
        {"channel": None},
        {"channel": 5},
        {"channel": ""},
        {"channel": "   "},
        {"channel": "\x00\x00"},
        {"channel": "Name", "channel_id": "UC" + "z" * 22},  # tab names another channel
        {"channel": "Name", "id": "UC" + "z" * 22},
    ],
)
def test_a_name_that_does_not_validate_is_unknown_and_the_count_survives(
    fields: dict[str, Any],
) -> None:
    tab_json = json.dumps({"thumbnails": [], **fields})
    runner = FakeRunner(completed(tab_json), completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.title, info.video_count) == (None, 455)


def test_a_name_is_stripped_cut_to_200_and_freed_of_nul() -> None:
    def title_of(name: str) -> str | None:
        runner = FakeRunner(completed(tab_with(channel=name)), completed(fixture("uploads")))
        return adapter(runner).fetch(CHANNEL).title  # type: ignore[no-any-return]

    assert title_of("  Name \n") == "Name"
    assert title_of("Na\x00me") == "Name"
    assert title_of("x" * 300) == "x" * 200


@pytest.mark.parametrize(
    "tab_out", [completed(stderr="ERROR: boom", returncode=1), completed("nope")]
)
def test_a_failing_or_non_json_tab_gives_no_name_and_keeps_the_count(tab_out: Any) -> None:
    runner = FakeRunner(tab_out, completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.title, info.video_count) == (None, 455)


def test_a_failing_logo_or_uploads_call_still_returns_the_name() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))
    assert adapter(runner, logo=ToolFailureError("x")).fetch(CHANNEL).title == "Joseph Carlson"

    runner = FakeRunner(
        completed(fixture("channel_tab")), completed(stderr="ERROR: boom", returncode=1)
    )
    assert adapter(runner).fetch(CHANNEL).title == "Joseph Carlson"


# --- the @handle from the same tab response (#468) ---


def test_the_recorded_channel_tab_gives_the_handle_from_uploader_id_with_two_calls() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert info.handle == "@JosephCarlsonShow"
    assert len(runner.calls) == 2  # the handle needs no third call


@pytest.mark.parametrize(
    "fields",
    [
        {},  # no uploader_id
        {"uploader_id": None},
        {"uploader_id": 5},
        {"uploader_id": CHANNEL},  # a channel ID is not a handle
        {"uploader_id": "@a b"},
        {"uploader_id": "@a%41"},
        {"uploader_id": "@Name", "channel_id": "UC" + "z" * 22},  # tab names another channel
        {"uploader_id": "@Name", "id": "UC" + "z" * 22},
    ],
)
def test_a_handle_that_does_not_validate_is_unknown_and_the_rest_survives(
    fields: dict[str, Any],
) -> None:
    tab_json = json.dumps({"thumbnails": [], "channel": "Name", **fields})
    runner = FakeRunner(completed(tab_json), completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.handle, info.video_count) == (None, 455)
    if "channel_id" in fields or "id" in fields:
        assert info.title is None  # the same guard as the name
    else:
        assert info.title == "Name"  # a bad handle never makes another part unknown


@pytest.mark.parametrize(
    "tab_out", [completed(stderr="ERROR: boom", returncode=1), completed("nope")]
)
def test_a_failed_tab_gives_no_handle_and_keeps_the_count(tab_out: Any) -> None:
    runner = FakeRunner(tab_out, completed(fixture("uploads")))

    info = adapter(runner).fetch(CHANNEL)

    assert (info.handle, info.video_count) == (None, 455)


def test_a_failing_logo_or_uploads_call_still_returns_the_handle() -> None:
    runner = FakeRunner(completed(fixture("channel_tab")), completed(fixture("uploads")))
    assert adapter(runner, logo=ToolFailureError("x")).fetch(CHANNEL).handle == (
        "@JosephCarlsonShow"
    )

    runner = FakeRunner(
        completed(fixture("channel_tab")), completed(stderr="ERROR: boom", returncode=1)
    )
    assert adapter(runner).fetch(CHANNEL).handle == "@JosephCarlsonShow"
