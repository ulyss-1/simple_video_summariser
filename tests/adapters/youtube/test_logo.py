"""Channel logo fetch refusals (issue #446). No network: a fake opener stands in."""

from __future__ import annotations

import logging
import urllib.error
import urllib.request
from typing import Any

import pytest

from adapters.youtube.logo import MAX_LOGO_BYTES, fetch_logo
from common.models import ChannelLogo

URL = "https://yt3.googleusercontent.com/ytc/AIdro_secret-token=s176"
JPEG = b"\xff\xd8\xff\xe0" + b"j" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 40
WEBP = b"RIFF\x10\x00\x00\x00WEBP" + b"w" * 40


class Headers:
    def __init__(self, content_type: str | None) -> None:
        self._type = content_type

    def get(self, name: str) -> str | None:
        return self._type if name.lower() == "content-type" else None


class Response:
    def __init__(self, body: bytes, content_type: str | None, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.headers = Headers(content_type)
        self.read_sizes: list[int] = []
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        return self._body if size < 0 else self._body[:size]

    def close(self) -> None:
        self.closed = True


class Opener:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.requests: list[urllib.request.Request] = []
        self.timeouts: list[float] = []

    def __call__(self, request: urllib.request.Request, *, timeout: float) -> Any:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


@pytest.mark.parametrize(
    ("body", "content_type"),
    [(JPEG, "image/jpeg"), (PNG, "image/png"), (WEBP, "image/webp"), (JPEG, "IMAGE/JPEG; q=1")],
)
def test_a_valid_logo_is_returned_with_the_type_derived_from_its_bytes(
    body: bytes, content_type: str
) -> None:
    opener = Opener(Response(body, content_type))

    logo = fetch_logo(URL, opener=opener)

    assert logo == ChannelLogo(body, content_type.split(";")[0].lower())
    assert opener.requests[0].full_url == URL
    assert not any(
        h.lower() in ("cookie", "authorization") for h in opener.requests[0].headers
    )


def test_the_timeout_is_at_most_fifteen_seconds() -> None:
    opener = Opener(Response(JPEG, "image/jpeg"))

    fetch_logo(URL, timeout=600, opener=opener)

    assert opener.timeouts == [15.0]


def test_a_body_of_exactly_the_cap_is_kept_and_one_byte_more_is_refused(
    caplog: pytest.LogCaptureFixture,
) -> None:
    at_cap = JPEG + b"x" * (MAX_LOGO_BYTES - len(JPEG))
    assert fetch_logo(URL, opener=Opener(Response(at_cap, "image/jpeg"))) is not None

    response = Response(at_cap + b"x", "image/jpeg")
    with caplog.at_level(logging.WARNING):
        assert fetch_logo(URL, opener=Opener(response)) is None
    assert response.read_sizes == [MAX_LOGO_BYTES + 1]  # read at most one byte past the cap
    assert response.closed


@pytest.mark.parametrize(
    "url",
    [
        "http://yt3.googleusercontent.com/a=s176",
        "ftp://yt3.googleusercontent.com/a=s176",
        "//yt3.googleusercontent.com/a=s176",
    ],
)
def test_a_url_that_is_not_https_is_refused_without_a_request(url: str) -> None:
    opener = Opener(Response(JPEG, "image/jpeg"))

    assert fetch_logo(url, opener=opener) is None
    assert opener.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/a=s176",
        "https://yt3.googleusercontent.com.evil.example/a=s176",
        "https://lh3.googleusercontent.com/a=s176",
        "https://user@yt3.googleusercontent.com/a=s176",
        "https://yt3.googleusercontent.com:8443/a=s176",
        "https://yt3.googleusercontent.com:bad/a=s176",
    ],
)
def test_a_host_outside_the_allow_list_is_refused_without_a_request(url: str) -> None:
    opener = Opener(Response(JPEG, "image/jpeg"))

    assert fetch_logo(url, opener=opener) is None
    assert opener.requests == []


def test_a_redirect_status_is_refused() -> None:
    assert fetch_logo(URL, opener=Opener(Response(b"", "image/jpeg", status=302))) is None


def test_a_redirect_raised_by_the_opener_is_refused_and_never_followed() -> None:
    error = urllib.error.HTTPError(URL, 302, "Found", {"Location": "https://evil.example/x"}, None)  # type: ignore[arg-type]

    assert fetch_logo(URL, opener=Opener(error)) is None


def test_the_default_opener_does_not_follow_a_redirect() -> None:
    from adapters.youtube.logo import _NoRedirect

    handler = _NoRedirect()
    request = urllib.request.Request(URL)

    assert handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example/") is None


def test_a_non_200_status_is_refused() -> None:
    assert fetch_logo(URL, opener=Opener(Response(JPEG, "image/jpeg", status=404))) is None


@pytest.mark.parametrize("content_type", ["image/svg+xml", "text/html", "image/gif", "", None])
def test_a_content_type_outside_jpeg_png_webp_is_refused(content_type: str | None) -> None:
    assert fetch_logo(URL, opener=Opener(Response(JPEG, content_type))) is None


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (PNG, "image/jpeg"),
        (JPEG, "image/png"),
        (b"RIFF\x10\x00\x00\x00WAVE" + b"x" * 20, "image/webp"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/jpeg"),
        (b"", "image/jpeg"),
    ],
)
def test_bytes_whose_magic_number_does_not_match_the_header_are_refused(
    body: bytes, content_type: str
) -> None:
    assert fetch_logo(URL, opener=Opener(Response(body, content_type))) is None


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("dns failed"),
        TimeoutError("timed out"),
        urllib.error.HTTPError(URL, 500, "boom", {}, None),  # type: ignore[arg-type]
    ],
)
def test_a_network_failure_is_a_refusal_not_an_exception(error: BaseException) -> None:
    assert fetch_logo(URL, opener=Opener(error)) is None


def test_every_refusal_logs_exactly_one_warning_with_the_reason_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cases: list[tuple[str, Opener]] = [
        ("http://yt3.googleusercontent.com/a=s176", Opener(Response(JPEG, "image/jpeg"))),
        ("https://evil.example/token-xyz", Opener(Response(JPEG, "image/jpeg"))),
        (URL, Opener(Response(b"", "image/jpeg", status=301))),
        (URL, Opener(Response(JPEG, "image/svg+xml"))),
        (URL, Opener(Response(PNG, "image/jpeg"))),
        (URL, Opener(Response(JPEG + b"x" * MAX_LOGO_BYTES, "image/jpeg"))),
        (URL, Opener(urllib.error.URLError("secret upstream text"))),
    ]
    for url, opener in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert fetch_logo(url, opener=opener) is None
        assert len(_warnings(caplog)) == 1
        text = _warnings(caplog)[0]
        assert "token-xyz" not in text
        assert "AIdro_secret-token" not in text
        assert "secret upstream text" not in text
        assert "googleusercontent" not in text


def test_a_success_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        fetch_logo(URL, opener=Opener(Response(JPEG, "image/jpeg")))

    assert _warnings(caplog) == []
