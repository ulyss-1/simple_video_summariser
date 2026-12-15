import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setupUser } from "../test/user";
import { routes } from "./index";

// #449: every page that shows a channel name shows what the API sends in `title` /
// `channel_title`, which is the display name. The stub returns a custom name there and a
// different YouTube title in `youtube_title`; no page but the Channels page may show the
// latter. `fetch` is a small fake of the API: one channel, one video.

const CH = "UC" + "a".repeat(22);
const VID = "vid00000001";
const MINE = "My own name";
const YT = "The YouTube title";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const channelItem = {
  channel_id: CH,
  title: MINE,
  youtube_title: YT,
  custom_title: MINE,
  active: true,
  added_at: "2026-09-01T10:00:00Z",
  video_count: 1,
  decoded_count: 1,
  has_logo: false,
  youtube_video_count: null,
  youtube_checked_at: null,
  handle: null,
};

const videoItem = {
  video_id: VID,
  title: "A video",
  channel_id: CH,
  channel_title: MINE,
  published_at: "2026-09-01T12:00:00Z",
  duration_sec: 60,
  latest_analysis_at: null,
  has_transcript: false,
  origin: "manual",
  unavailable: null,
  status: "idle",
  active_job: null,
  last_failure: null,
  last_cancelled: null,
};

// What the app asks, by path. Anything else is a 404, so a page's secondary
// requests fail quietly and only the name under test matters.
const answers: Record<string, unknown> = {
  "/api/channels": { items: [channelItem], total: 1, offset: 0, limit: 200 },
  [`/api/channels/${CH}`]: {
    channel_id: CH,
    title: MINE,
    youtube_title: YT,
    custom_title: MINE,
    active: true,
    monitor_from: "2026-09-02T00:00:00Z",
    handle: null,
    added_at: "2026-09-01T10:00:00Z",
    video_count: 1,
  },
  "/api/videos": { items: [videoItem], total: 1, offset: 0, limit: 50 },
  [`/api/videos/${VID}`]: {
    ...videoItem,
    transcript: null,
    analysis: null,
    progress: null,
  },
  "/api/search": {
    results: [
      {
        video_id: VID,
        title: "A video",
        channel_id: CH,
        channel_title: MINE,
        published_at: "2026-09-01T12:00:00Z",
        duration_sec: 60,
        unavailable: null,
        transcript_source: "whisper",
        matched_in: ["transcript"],
        channel_match: null,
        channel_handle_match: null,
        excerpts: [
          { spans: [{ text: "zebra", match: true }], start_sec: null },
        ],
      },
    ],
    limit: 20,
    offset: 0,
    has_more: false,
  },
  "/api/deleted-videos": {
    items: [
      {
        video_id: VID,
        title: "A video",
        channel_id: CH,
        channel_title: MINE,
        deleted_at: "2026-10-01T10:00:00Z",
        restorable: true,
      },
    ],
    total: 1,
  },
  "/api/ops/channels": {
    items: [
      {
        channel_id: CH,
        title: MINE,
        poll_failing_since: "2026-10-01T00:00:00Z",
        poll_failures: 2,
        last_poll_err: null,
        feed_gap_detected_at: null,
        feed_gap_reason: null,
      },
    ],
  },
  "/api/ops/jobs": { items: [], next_before_id: null },
  "/api/healthz": { status: "ok", queue: {} },
};

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      return Promise.resolve(
        path in answers ? json(answers[path]) : json({ detail: "none" }, 404),
      );
    }),
  );
});

function mount(entry: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, { initialEntries: [entry] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const main = () => within(screen.getByRole("main"));
const page = () => screen.getByRole("main").textContent ?? "";

describe("the display name is what every page shows", () => {
  it("shows it in the Library table, the filter panel and the active-filter group", async () => {
    mount(`/?channel=${CH}`);

    const row = await main().findByRole("row", { name: /A video/ });
    expect(within(row).getByText(MINE)).toBeTruthy();
    const group = main().getByRole("group", { name: "Active filters" });
    expect(within(group).getByText(MINE, { selector: "strong" })).toBeTruthy();
    await setupUser().click(main().getByRole("button", { name: /^Filter/ }));
    expect(await main().findByRole("checkbox", { name: MINE })).toBeTruthy();
    expect(page()).not.toContain(YT);
  });

  it("shows it on the video page", async () => {
    mount(`/videos/${VID}`);

    expect(await main().findByText(MINE, { exact: false })).toBeTruthy();
    expect(page()).not.toContain(YT);
  });

  it("shows it on the Channels page in the title, the accessible names and the status", async () => {
    mount("/channels");

    expect(await main().findByText(MINE, { selector: "strong" })).toBeTruthy();
    for (const verb of [
      "Open",
      "Unfollow",
      "Delete",
      "Edit name of",
      "Reset name of",
    ]) {
      expect(main().getByLabelText(`${verb} ${MINE}`)).toBeTruthy();
    }
    await setupUser().click(
      main().getByRole("button", { name: `Unfollow ${MINE}` }),
    );
    expect(main().getByText(/^Stop following My own name\?/)).toBeTruthy();
  });

  it("shows it in the catalog page header section", async () => {
    mount(`/channels/${CH}/catalog`);

    expect(await main().findByText(MINE, { exact: false })).toBeTruthy();
    expect(page()).not.toContain(YT);
  });

  it("shows it in the backfill channel picker", async () => {
    mount("/");

    expect(await main().findByRole("option", { name: MINE })).toBeTruthy();
  });

  it("shows it in the search results", async () => {
    mount("/search?q=zebra");

    expect(await main().findByText(MINE, { exact: false })).toBeTruthy();
    expect(page()).not.toContain(YT);
  });

  it("shows it in Recently deleted", async () => {
    mount("/deleted");

    expect(await main().findByText(MINE)).toBeTruthy();
    expect(page()).not.toContain(YT);
  });

  it("shows it in the Ops channel rows", async () => {
    mount("/ops");

    expect(await main().findByRole("rowheader", { name: MINE })).toBeTruthy();
    expect(page()).not.toContain(YT);
  });
});
