"""``list_videos`` / ``get_video``: the library read model (issue #42)."""

from __future__ import annotations

import zoneinfo
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from common.models import ActiveJob, JobCancelled, JobFailure
from common.repo.videos import get_video, list_videos
from tests.common.repo import read_seed as seed

pytestmark = pytest.mark.integration

CH = "UC" + "c" * 22


def test_every_status_rule_and_precedence_case(conn: psycopg.Connection[Any]) -> None:
    expected = seed.status_matrix(conn)

    page = list_videos(conn, limit=200)

    assert {v.video_id: v.status for v in page.items} == expected
    for video_id, status in expected.items():
        detail = get_video(conn, video_id)
        assert detail is not None
        assert detail.status == status


def test_a_done_video_with_a_pending_reanalysis_shows_its_active_job(
    conn: psycopg.Connection[Any],
) -> None:
    seed.status_matrix(conn)

    detail = get_video(conn, "pr_donepend")

    assert detail is not None
    assert detail.active_job is not None
    assert (detail.active_job.kind, detail.active_job.state) == ("analyze", "pending")
    assert detail.latest_analysis_at == seed.at(1)


def test_the_active_job_earliest_in_the_pipeline_wins_then_the_oldest(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "aj000000001")
    seed.job(conn, "aj000000001", "zzz_other", "pending", created=0)
    seed.job(conn, "aj000000001", "analyze", "running", created=1)
    seed.job(conn, "aj000000001", "transcribe", "pending", created=3, dedupe_key="b")
    oldest = seed.job(conn, "aj000000001", "transcribe", "pending", created=2)
    seed.job(conn, "aj000000001", "transcribe", "pending", created=2, dedupe_key="a")

    detail = get_video(conn, "aj000000001")

    assert detail is not None
    assert detail.active_job == ActiveJob(oldest, "transcribe", "pending")


def test_ingest_beats_every_other_kind(conn: psycopg.Connection[Any]) -> None:
    seed.video(conn, "aj000000002")
    seed.job(conn, "aj000000002", "analyze", "running", created=0)
    ingest = seed.job(conn, "aj000000002", "ingest", "pending", created=9)

    detail = get_video(conn, "aj000000002")

    assert detail is not None
    assert detail.active_job == ActiveJob(ingest, "ingest", "pending")


def test_last_failure_is_the_newest_dead_job_without_last_error(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "lf000000001")
    seed.job(conn, "lf000000001", "ingest", "dead", created=1, error_class="RATE_LIMITED")
    newest = seed.job(
        conn, "lf000000001", "ingest", "dead", created=2, error_class="BUG",
        last_error="Traceback: secret", finished_at=seed.at(3),
    )
    seed.job(conn, "lf000000001", "ingest", "pending", created=4)

    detail = get_video(conn, "lf000000001")

    assert detail is not None
    assert detail.status == "processing"
    assert detail.last_failure == JobFailure(newest, "ingest", "BUG", seed.at(3))
    assert not hasattr(detail.last_failure, "last_error")


def test_two_dead_jobs_at_the_same_instant_report_the_higher_id(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "lf000000002")
    seed.job(conn, "lf000000002", "ingest", "dead", created=1, error_class="A")
    later = seed.job(conn, "lf000000002", "ingest", "dead", created=1, error_class="B")

    detail = get_video(conn, "lf000000002")

    assert detail is not None
    assert detail.last_failure is not None
    assert detail.last_failure.job_id == later


def test_no_jobs_means_no_active_job_and_no_failure(conn: psycopg.Connection[Any]) -> None:
    seed.video(conn, "nj000000001")

    detail = get_video(conn, "nj000000001")

    assert detail is not None
    assert (detail.active_job, detail.last_failure, detail.latest_analysis_at) == (None, None, None)


def test_latest_analysis_at_prefers_the_configured_model_and_prompt(
    conn: psycopg.Connection[Any],
) -> None:
    # Two analyses: an older 'prod' one and a newer 'eval' one (another model and
    # prompt). The default is newest-wins; the configured preference picks the
    # prod one so an eval run does not change the Library timestamp/status (#146).
    seed.video(conn, "vprefer0001")
    tid = seed.transcript(conn, "vprefer0001")
    seed.analysis(conn, "vprefer0001", tid, created=1, model="prod", prompt_version="v1")
    seed.analysis(conn, "vprefer0001", tid, created=5, model="eval", prompt_version="v2")

    default = get_video(conn, "vprefer0001")
    assert default is not None and default.latest_analysis_at == seed.at(5)

    preferred = get_video(conn, "vprefer0001", prefer_model="prod", prefer_prompt_version="v1")
    assert preferred is not None
    assert preferred.latest_analysis_at == seed.at(1)
    assert preferred.status == "done"  # preference falls back, never hides an analysis

    [item] = [
        v
        for v in list_videos(conn, prefer_model="prod", prefer_prompt_version="v1").items
        if v.video_id == "vprefer0001"
    ]
    assert item.latest_analysis_at == seed.at(1)


def test_has_transcript_is_true_only_for_a_video_with_a_transcript(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "ht000000001")
    seed.video(conn, "ht000000002")
    seed.transcript(conn, "ht000000002")

    by_id = {v.video_id: v for v in list_videos(conn).items}

    assert by_id["ht000000001"].has_transcript is False
    assert by_id["ht000000002"].has_transcript is True
    detail = get_video(conn, "ht000000002")
    assert detail is not None
    assert detail.has_transcript is True


def test_jobs_without_a_video_row_are_not_listed(conn: psycopg.Connection[Any]) -> None:
    seed.job(conn, "orphan00001", "ingest", "dead", created=1)

    assert list_videos(conn).total == 0
    assert get_video(conn, "orphan00001") is None


def test_a_stub_row_returns_nulls(conn: psycopg.Connection[Any]) -> None:
    seed.video(conn, "stub0000001")

    [item] = list_videos(conn).items

    assert item.video_id == "stub0000001"
    assert (item.title, item.channel_id, item.channel_title, item.published_at,
            item.duration_sec, item.unavailable) == (None, None, None, None, None, None)
    assert item.origin == "adhoc"


def test_channel_title_comes_from_the_channels_row(conn: psycopg.Connection[Any]) -> None:
    seed.channel(conn, CH, "Chan")
    seed.video(conn, "ct000000001", channel_id=CH, title="T", duration_sec=5, origin="rss")

    [item] = list_videos(conn).items

    assert (item.channel_id, item.channel_title, item.title, item.duration_sec, item.origin) == (
        CH, "Chan", "T", 5, "rss",
    )


def test_order_is_total_and_pages_cover_every_video_once(conn: psycopg.Connection[Any]) -> None:
    same = datetime(2026, 5, 1, tzinfo=UTC)
    seed.video(conn, "o_newest001", published_at=datetime(2026, 6, 1, tzinfo=UTC))
    seed.video(conn, "o_same_c01x", published_at=same, discovered_at=seed.at(1))
    seed.video(conn, "o_same_b01x", published_at=same, discovered_at=seed.at(0))
    seed.video(conn, "o_same_a01x", published_at=same, discovered_at=seed.at(0))
    seed.video(conn, "o_nullpub01", published_at=None, discovered_at=seed.at(5))
    seed.video(conn, "o_nullpub02", published_at=None, discovered_at=seed.at(9))

    walked: list[str] = []
    offset = 0
    while True:
        page = list_videos(conn, offset=offset, limit=2)
        assert page.total == 6
        if not page.items:
            break
        walked.extend(v.video_id for v in page.items)
        offset += 2

    assert walked == [
        "o_newest001",
        "o_same_c01x",
        "o_same_a01x",
        "o_same_b01x",
        "o_nullpub02",
        "o_nullpub01",
    ]


@pytest.mark.parametrize(
    ("sort", "order", "expected"),
    [
        ("title", "asc", ["sort_titlea", "sort_titleb", "sort_nullttl"]),
        ("title", "desc", ["sort_titleb", "sort_titlea", "sort_nullttl"]),
        ("channel", "asc", ["sort_titlea", "sort_titleb", "sort_nullttl"]),
        ("channel", "desc", ["sort_titleb", "sort_titlea", "sort_nullttl"]),
        ("published", "asc", ["sort_titlea", "sort_titleb", "sort_nullttl"]),
        ("published", "desc", ["sort_titleb", "sort_titlea", "sort_nullttl"]),
    ],
)
def test_text_and_published_sorts_are_directional_and_null_last(
    conn: psycopg.Connection[Any], sort: str, order: str, expected: list[str]
) -> None:
    a = "UC" + "a" * 22
    b = "UC" + "b" * 22
    seed.channel(conn, a, "alpha")
    seed.channel(conn, b, "Zulu")
    seed.video(
        conn, "sort_titleb", channel_id=b, title="zulu",
        published_at=datetime(2026, 2, 1, tzinfo=UTC),
    )
    seed.video(
        conn, "sort_titlea", channel_id=a, title="Alpha",
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    seed.video(conn, "sort_nullttl", title=None, published_at=None)

    page = list_videos(conn, sort=sort, order=order)

    assert [v.video_id for v in page.items] == expected


def test_multi_sort_respects_requested_precedence_and_published_implicit_tie(
    conn: psycopg.Connection[Any],
) -> None:
    a = "UC" + "a" * 22
    b = "UC" + "b" * 22
    published = datetime(2026, 1, 1, tzinfo=UTC)
    seed.channel(conn, a, "Alpha")
    seed.channel(conn, b, "Beta")
    seed.video(conn, "multi000001", channel_id=a, title="Zulu", published_at=published,
               discovered_at=seed.at(1))
    seed.video(conn, "multi000002", channel_id=a, title="Alpha", published_at=published,
               discovered_at=seed.at(2))
    seed.video(conn, "multi000003", channel_id=b, title="Middle", published_at=published,
               discovered_at=seed.at(3))

    two = list_videos(conn, sorts=(("channel", "asc"), ("title", "asc")))
    three = list_videos(
        conn, sorts=(("published", "desc"), ("channel", "desc"), ("title", "asc"))
    )

    assert [v.video_id for v in two.items] == ["multi000002", "multi000001", "multi000003"]
    assert [v.video_id for v in three.items] == ["multi000003", "multi000002", "multi000001"]


def test_two_key_sort_walks_filtered_pages_with_case_null_and_secondary_status(
    conn: psycopg.Connection[Any],
) -> None:
    included = "UC" + "i" * 22
    excluded = "UC" + "x" * 22
    seed.channel(conn, included, "Included")
    seed.channel(conn, excluded, "Excluded")
    seed.video(conn, "ms_done0001", channel_id=included, title="Alpha")
    transcript_id = seed.transcript(conn, "ms_done0001")
    seed.analysis(conn, "ms_done0001", transcript_id, created=1)
    seed.video(conn, "ms_idle0001", channel_id=included, title="alpha")
    seed.video(conn, "ms_fail0001", channel_id=included, title="Beta")
    seed.job(conn, "ms_fail0001", "ingest", "dead", created=1)
    seed.video(conn, "ms_null0001", channel_id=included, title=None)
    seed.video(conn, "ms_excl0001", channel_id=excluded, title="Aardvark")

    walked = [
        video.video_id
        for offset in (0, 2)
        for video in list_videos(
            conn,
            channel_ids=[included],
            sorts=(("title", "asc"), ("status", "desc")),
            offset=offset,
            limit=2,
        ).items
    ]

    assert walked == ["ms_idle0001", "ms_done0001", "ms_fail0001", "ms_null0001"]
    assert len(walked) == len(set(walked))


def test_three_key_sort_walks_pages_with_secondary_case_and_tertiary_nulls(
    conn: psycopg.Connection[Any],
) -> None:
    lower = "UC" + "l" * 22
    upper = "UC" + "u" * 22
    seed.channel(conn, lower, "channel")
    seed.channel(conn, upper, "CHANNEL")
    seed.video(conn, "ord_new0001", channel_id=lower, published_at=seed.at(3))
    seed.video(conn, "ord_tie0001", channel_id=upper, published_at=seed.at(2))
    seed.video(conn, "ord_tie0002", channel_id=lower, published_at=seed.at(2))
    seed.video(conn, "ord_null001", channel_id=lower, published_at=None)
    seed.video(conn, "ord_chan001", channel_id=None, published_at=seed.at(4))
    seed.video(conn, "ord_proc001", channel_id=lower, published_at=seed.at(5))
    seed.job(conn, "ord_proc001", "ingest", "pending", created=1)

    walked = [
        video.video_id
        for offset in (0, 2, 4)
        for video in list_videos(
            conn,
            sorts=(("status", "asc"), ("channel", "asc"), ("published", "desc")),
            offset=offset,
            limit=2,
        ).items
    ]

    assert walked == [
        "ord_new0001",
        "ord_tie0001",
        "ord_tie0002",
        "ord_null001",
        "ord_chan001",
        "ord_proc001",
    ]
    assert len(walked) == len(set(walked))


def test_case_only_text_ties_use_video_id_ascending(conn: psycopg.Connection[Any]) -> None:
    lower = "UC" + "l" * 22
    upper = "UC" + "u" * 22
    seed.channel(conn, lower, "channel")
    seed.channel(conn, upper, "CHANNEL")
    seed.video(conn, "case_tie002", channel_id=lower, title="title")
    seed.video(conn, "case_tie001", channel_id=upper, title="TITLE")

    for sort in ("title", "channel"):
        for order in ("asc", "desc"):
            assert [v.video_id for v in list_videos(conn, sort=sort, order=order).items] == [
                "case_tie001",
                "case_tie002",
            ]


def test_published_ties_keep_discovered_desc_then_id_asc_in_both_directions(
    conn: psycopg.Connection[Any],
) -> None:
    published = datetime(2026, 1, 1, tzinfo=UTC)
    seed.video(conn, "pub_tie0002", published_at=published, discovered_at=seed.at(2))
    seed.video(conn, "pub_tie0001", published_at=published, discovered_at=seed.at(2))
    seed.video(conn, "pub_older01", published_at=published, discovered_at=seed.at(1))

    expected = ["pub_tie0001", "pub_tie0002", "pub_older01"]
    assert [v.video_id for v in list_videos(conn).items] == expected
    assert [v.video_id for v in list_videos(conn, sort="published", order="asc").items] == expected


def test_status_sort_is_alphabetical_by_filter_label_and_done_reanalysis_stays_done(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "rank_idle01")
    seed.video(conn, "rank_proc01")
    seed.job(conn, "rank_proc01", "ingest", "pending", created=1)
    seed.video(conn, "rank_done01")
    transcript_id = seed.transcript(conn, "rank_done01")
    seed.analysis(conn, "rank_done01", transcript_id, created=1)
    seed.job(conn, "rank_done01", "analyze", "pending", created=2)
    seed.video(conn, "rank_unav01", unavailable="removed")
    seed.video(conn, "rank_fail01")
    seed.job(conn, "rank_fail01", "ingest", "dead", created=1)
    seed.video(conn, "rank_canc01")
    seed.job(conn, "rank_canc01", "ingest", "dead", created=1, error_class="CANCELLED")
    # Analysed, Failed, Not processed (idle and cancelled tie: video_id), Processing, Unavailable
    ascending = [
        "rank_done01", "rank_fail01", "rank_canc01", "rank_idle01", "rank_proc01", "rank_unav01",
    ]

    assert [v.video_id for v in list_videos(conn, sort="status", order="asc").items] == ascending
    assert [v.video_id for v in list_videos(conn, sort="status", order="desc").items] == [
        "rank_unav01", "rank_proc01", "rank_canc01", "rank_idle01", "rank_fail01", "rank_done01",
    ]  # ties keep video_id ASC


def test_each_sort_walks_filtered_pages_once(conn: psycopg.Connection[Any]) -> None:
    other = "UC" + "o" * 22
    seed.channel(conn, CH, "Same")
    seed.channel(conn, other, "Other")
    for video_id in ("walk0000001", "walk0000002", "walk0000003"):
        seed.video(
            conn, video_id, channel_id=CH, title="Same",
            published_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    seed.video(conn, "excluded001", channel_id=other, title="Same")

    for sort in ("title", "published", "status", "channel"):
        for order in ("asc", "desc"):
            walked = [
                video.video_id
                for offset in (0, 2)
                for video in list_videos(
                    conn, channel_ids=[CH], sort=sort, order=order, offset=offset, limit=2
                ).items
            ]
            assert walked == ["walk0000001", "walk0000002", "walk0000003"]


def test_filters_combine_with_and(conn: psycopg.Connection[Any]) -> None:
    other = "UC" + "o" * 22
    seed.channel(conn, CH)
    seed.channel(conn, other)
    seed.video(conn, "f_in_000001", channel_id=CH, published_at=datetime(2026, 9, 1, tzinfo=UTC))
    seed.job(conn, "f_in_000001", "ingest", "pending", created=1)
    seed.video(conn, "f_idle00001", channel_id=CH, published_at=datetime(2026, 9, 1, tzinfo=UTC))
    seed.video(conn, "f_other0001", channel_id=other,
               published_at=datetime(2026, 9, 1, tzinfo=UTC))
    seed.job(conn, "f_other0001", "ingest", "pending", created=1)
    seed.video(conn, "f_early0001", channel_id=CH, published_at=datetime(2026, 8, 31, 23, 59,
                                                                          tzinfo=UTC))
    seed.job(conn, "f_early0001", "ingest", "pending", created=1)

    page = list_videos(
        conn,
        channel_ids=[CH],
        statuses=["processing"],
        published_after=datetime(2026, 9, 1, tzinfo=UTC),
        published_before=datetime(2026, 9, 2, tzinfo=UTC),
    )

    assert [v.video_id for v in page.items] == ["f_in_000001"]
    assert page.total == 1


def test_published_after_is_inclusive_and_before_is_exclusive(
    conn: psycopg.Connection[Any],
) -> None:
    edge = datetime(2026, 9, 1, tzinfo=UTC)
    seed.video(conn, "d_edge00001", published_at=edge)
    seed.video(conn, "d_null00001", published_at=None)

    assert [v.video_id for v in list_videos(conn, published_after=edge).items] == ["d_edge00001"]
    assert list_videos(conn, published_before=edge).total == 0
    assert list_videos(conn, published_after=edge, published_before=edge).total == 0


def test_total_counts_every_match_and_offset_beyond_total_is_empty(
    conn: psycopg.Connection[Any],
) -> None:
    for i in range(5):
        seed.video(conn, f"tot{i:08d}", discovered_at=seed.at(i))

    last = list_videos(conn, offset=4, limit=2)
    beyond = list_videos(conn, offset=5, limit=2)
    far = list_videos(conn, offset=1_000_000, limit=2)

    assert (len(last.items), last.total) == (1, 5)
    assert (beyond.items, beyond.total) == ((), 5)
    assert (far.items, far.total) == ((), 5)


def test_an_empty_database_and_an_unknown_channel_return_nothing(
    conn: psycopg.Connection[Any],
) -> None:
    assert list_videos(conn).items == ()
    assert list_videos(conn).total == 0
    seed.video(conn, "x0000000001")
    assert list_videos(conn, channel_ids=["UC" + "z" * 22]).total == 0


def test_a_page_uses_a_fixed_number_of_statements(conn: psycopg.Connection[Any]) -> None:
    def statements(n: int) -> int:
        conn.execute("DELETE FROM jobs")
        conn.execute("DELETE FROM videos")
        for i in range(n):
            seed.video(conn, f"n{i:010d}")
            seed.job(conn, f"n{i:010d}", "ingest", "dead", created=i)
        queries: list[str] = []

        class Spy:
            def execute(self, query: Any, params: Any = None) -> Any:
                queries.append(str(query))
                return conn.execute(query, params)

        page = list_videos(Spy(), limit=200)  # type: ignore[arg-type]
        assert len(page.items) == n
        return len(queries)

    assert statements(1) == statements(40)


def test_date_filters_do_not_depend_on_the_session_time_zone(
    conn: psycopg.Connection[Any],
) -> None:
    conn.execute("SET TimeZone = 'Asia/Tokyo'")
    seed.video(conn, "tz000000001", published_at=datetime(2026, 9, 1, tzinfo=UTC))

    tokyo_midnight = datetime(2026, 9, 1, tzinfo=zoneinfo.ZoneInfo("Asia/Tokyo"))

    assert list_videos(conn, published_after=datetime(2026, 9, 1, tzinfo=UTC)).total == 1
    assert list_videos(conn, published_before=tokyo_midnight).total == 0


def test_a_cancelled_job_is_idle_not_failed_and_never_the_last_failure(
    conn: psycopg.Connection[Any],
) -> None:
    """A user's cancel (#237) is not a failure: ``idle`` without an analysis, ``done`` with one."""
    seed.video(conn, "cn_idle00001")
    seed.job(conn, "cn_idle00001", "ingest", "dead", created=1, error_class="CANCELLED")
    seed.video(conn, "cn_done00001")
    transcript_id = seed.transcript(conn, "cn_done00001")
    seed.analysis(conn, "cn_done00001", transcript_id, created=1)
    seed.job(conn, "cn_done00001", "analyze", "dead", created=2, error_class="CANCELLED")
    seed.video(conn, "cn_fail00001")
    seed.job(conn, "cn_fail00001", "ingest", "dead", created=1, error_class="BUG")
    seed.job(conn, "cn_fail00001", "transcribe", "dead", created=2, error_class="CANCELLED")

    statuses = {v.video_id: v.status for v in list_videos(conn, limit=200).items}
    failed = {v.video_id for v in list_videos(conn, statuses=["failed"], limit=200).items}

    assert statuses["cn_idle00001"] == "idle"
    assert statuses["cn_done00001"] == "done"
    assert "cn_idle00001" not in failed and "cn_done00001" not in failed
    for video_id in ("cn_idle00001", "cn_done00001"):
        detail = get_video(conn, video_id)
        assert detail is not None
        assert detail.last_failure is None
    older = get_video(conn, "cn_fail00001")
    assert older is not None
    assert older.last_failure is not None and older.last_failure.error_class == "BUG"


def test_last_cancelled_is_set_exactly_when_the_newest_job_was_cancelled(
    conn: psycopg.Connection[Any],
) -> None:
    """#300: the page tells a cancelled video from a never-processed one."""
    seed.video(conn, "lc_newest001")
    seed.job(conn, "lc_newest001", "ingest", "done", created=1)
    newest = seed.job(
        conn, "lc_newest001", "transcribe", "dead", created=2, error_class="CANCELLED",
        finished_at=seed.at(5),
    )
    seed.video(conn, "lc_pending01")
    seed.job(conn, "lc_pending01", "ingest", "dead", created=1, error_class="CANCELLED")
    seed.job(conn, "lc_pending01", "ingest", "pending", created=2)
    seed.video(conn, "lc_done00001")
    seed.job(conn, "lc_done00001", "ingest", "dead", created=1, error_class="CANCELLED")
    seed.job(conn, "lc_done00001", "ingest", "done", created=2)
    seed.video(conn, "lc_other0001")
    seed.job(conn, "lc_other0001", "ingest", "dead", created=1, error_class="CANCELLED")
    seed.job(conn, "lc_other0001", "ingest", "dead", created=2, error_class="BUG")
    seed.video(conn, "lc_nojobs001")

    cancelled = get_video(conn, "lc_newest001")
    others = {
        v: get_video(conn, v)
        for v in ("lc_pending01", "lc_done00001", "lc_other0001", "lc_nojobs001")
    }

    assert cancelled is not None
    assert cancelled.last_cancelled == JobCancelled(newest, "transcribe", seed.at(5))
    assert cancelled.status == "idle"
    for video_id, detail in others.items():
        assert detail is not None
        assert detail.last_cancelled is None, video_id
    other = others["lc_other0001"]
    assert other is not None and other.last_failure is not None
    assert other.status == "failed"


def test_two_jobs_created_at_the_same_instant_use_the_higher_id_for_last_cancelled(
    conn: psycopg.Connection[Any],
) -> None:
    seed.video(conn, "lc_tie000001")
    seed.job(conn, "lc_tie000001", "ingest", "dead", created=1, error_class="CANCELLED")
    seed.job(conn, "lc_tie000001", "ingest", "done", created=1, dedupe_key="b")

    detail = get_video(conn, "lc_tie000001")

    assert detail is not None
    assert detail.last_cancelled is None


def test_repeated_channel_and_status_filters_or_within_and_between(
    conn: psycopg.Connection[Any],
) -> None:
    chans = ["UC" + c * 22 for c in "abc"]
    for chan in chans:
        seed.channel(conn, chan, chan[2])
    # a: done, failed; b: done, idle; c: processing, failed
    seed.video(conn, "f_a_done001", channel_id=chans[0])
    seed.analysis(conn, "f_a_done001", seed.transcript(conn, "f_a_done001"), created=1)
    seed.video(conn, "f_a_fail001", channel_id=chans[0])
    seed.job(conn, "f_a_fail001", "ingest", "dead", created=1)
    seed.video(conn, "f_b_done001", channel_id=chans[1])
    seed.analysis(conn, "f_b_done001", seed.transcript(conn, "f_b_done001"), created=1)
    seed.video(conn, "f_b_idle001", channel_id=chans[1])
    seed.video(conn, "f_c_proc001", channel_id=chans[2])
    seed.job(conn, "f_c_proc001", "ingest", "pending", created=1)
    seed.video(conn, "f_c_fail001", channel_id=chans[2])
    seed.job(conn, "f_c_fail001", "ingest", "dead", created=1)

    def ids(**kw: Any) -> set[str]:
        return {v.video_id for v in list_videos(conn, limit=200, **kw).items}

    assert ids(channel_ids=chans[:2]) == {
        "f_a_done001", "f_a_fail001", "f_b_done001", "f_b_idle001",
    }
    assert ids(statuses=["done", "failed"]) == {
        "f_a_done001", "f_a_fail001", "f_b_done001", "f_c_fail001",
    }
    assert ids(channel_ids=[chans[0], chans[2]], statuses=["failed", "idle"]) == {
        "f_a_fail001", "f_c_fail001",
    }
    assert ids(channel_ids=[chans[1]]) == {"f_b_done001", "f_b_idle001"}
    assert len(ids(channel_ids=[], statuses=None)) == 6
    page = list_videos(conn, channel_ids=chans[:2], statuses=["done", "idle"], limit=1, offset=2)
    assert page.total == 3 and len(page.items) == 1
