import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { components } from "../api";
import { NARROW_LAYOUT_QUERY } from "../lib/useMediaQuery";
import { setupUser } from "../test/user";
import { Library } from "./Library";

// #466 item 4: the Library list is a table from 640 px up and stacked cards below.
const user = setupUser;

type VideoItem = components["schemas"]["VideoItem"];

function vid(n: number, over: Partial<VideoItem> = {}): VideoItem {
  return {
    video_id: `v${String(n).padStart(10, "0")}`,
    title: `Title ${n}`,
    channel_id: null,
    channel_title: null,
    published_at: "2026-09-01T12:00:00Z",
    duration_sec: 60,
    latest_analysis_at: null,
    has_transcript: false,
    origin: "manual",
    unavailable: null,
    status: "done",
    active_job: null,
    last_failure: null,
    last_cancelled: null,
    ...over,
  };
}

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

let server: VideoItem[];

function stubFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/channels"))
        return Promise.resolve(
          json({ items: [], total: 0, offset: 0, limit: 200 }),
        );
      return Promise.resolve(
        json({ items: server, total: server.length, offset: 0, limit: 50 }),
      );
    }),
  );
}

/** Stubs matchMedia for the 640 px query; the returned function flips it and fires the change event. */
function stubWidth(wide: boolean) {
  const listeners = new Set<() => void>();
  const mq = {
    matches: wide,
    addEventListener: (_: string, l: () => void) => listeners.add(l),
    removeEventListener: (_: string, l: () => void) => listeners.delete(l),
  };
  vi.stubGlobal("matchMedia", (q: string) => {
    if (q !== NARROW_LAYOUT_QUERY)
      throw new Error(`unexpected media query ${q}`);
    return mq;
  });
  return (next: boolean) => {
    mq.matches = next;
    act(() => listeners.forEach((l) => l()));
  };
}

async function settle() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

async function mount(entry = "/") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter([{ path: "/", element: <Library /> }], {
    initialEntries: [entry],
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await settle();
  return { router };
}

const region = () => screen.getByRole("region", { name: "Videos" });
const cards = () => within(region()).queryAllByRole("listitem");
const sortGroup = () => screen.getByRole("group", { name: "Sort" });
const SORT_NAMES = [
  "Sort by Title ascending",
  "Sort by Channel ascending",
  "Sort by Published ascending",
  "Sort by Status ascending",
];

beforeEach(() => {
  vi.useFakeTimers();
  server = [
    vid(1, {
      title: "A very long title that goes on and on",
      channel_id: "UCaaaaaaaaaaaaaaaaaaaaaa",
      channel_title: "A long channel name",
      has_transcript: true,
    }),
    vid(2, {
      status: "failed",
      last_failure: {
        kind: "transcribe",
        error_class: "NO_CAPTIONS",
      } as VideoItem["last_failure"],
    }),
    vid(3, { title: null }),
  ];
  stubFetch();
});

describe("narrow: cards", () => {
  it("has no table, header or row; one list item per video; no tabindex on the region", async () => {
    stubWidth(false);
    await mount();
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(screen.queryAllByRole("columnheader")).toHaveLength(0);
    expect(screen.queryAllByRole("row")).toHaveLength(0);
    expect(cards()).toHaveLength(3);
    expect(region().hasAttribute("tabindex")).toBe(false);
  });

  it("shows the same controls once each: checkbox, title link, channel button, status, transcript link", async () => {
    stubWidth(false);
    await mount();
    const first = cards()[0]!;
    expect(
      within(first).getByRole("checkbox", {
        name: "Select A very long title that goes on and on",
      }),
    ).toBeTruthy();
    expect(
      within(first)
        .getByRole("link", { name: "A very long title that goes on and on" })
        .getAttribute("href"),
    ).toBe("/videos/v0000000001");
    expect(
      within(first).getByRole("button", { name: "A long channel name" }),
    ).toBeTruthy();
    expect(
      within(first)
        .getByRole("link", { name: "Transcript" })
        .getAttribute("href"),
    ).toBe("/videos/v0000000001/transcript");
    expect(
      Array.from(first.querySelectorAll("dt")).map((e) => e.textContent),
    ).toEqual(["Channel", "Published", "Status", "Transcript"]);
    const second = cards()[1]!;
    expect(within(second).getByText("Unknown channel")).toBeTruthy();
    expect(within(second).getByText("Not yet")).toBeTruthy();
    expect(second.textContent).toContain("NO_CAPTIONS");
    // A video with no title is named by its ID, as in the table.
    expect(
      within(cards()[2]!).getByRole("checkbox", { name: "Select v0000000003" }),
    ).toBeTruthy();
  });

  it("has the four sort buttons once each, with the table headers names, in a Sort group", async () => {
    stubWidth(false);
    await mount();
    // Published is the primary key (descending), so a press asks for ascending.
    const buttons = within(sortGroup()).getAllByRole("button");
    expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual([
      "Sort by Title ascending",
      "Sort by Channel ascending",
      "Sort by Published ascending",
      "Sort by Status ascending",
    ]);
    for (const name of SORT_NAMES)
      expect(screen.getAllByRole("button", { name })).toHaveLength(1);
  });

  it("a sort click changes the URL as the table header does", async () => {
    stubWidth(false);
    const { router } = await mount();
    await user().click(
      screen.getByRole("button", { name: "Sort by Title ascending" }),
    );
    await settle();
    expect(router.state.location.search).toContain("sort=title");
    expect(
      screen.getByRole("button", { name: "Sort by Title descending" })
        .textContent,
    ).toBe("Title ↑");
  });

  it("a channel button filters by that channel", async () => {
    stubWidth(false);
    const { router } = await mount();
    await user().click(
      within(cards()[0]!).getByRole("button", { name: "A long channel name" }),
    );
    await settle();
    expect(router.state.location.search).toContain(
      "channel=UCaaaaaaaaaaaaaaaaaaaaaa",
    );
  });

  it("a selection and an open delete confirmation survive crossing 640 px both ways", async () => {
    const flip = stubWidth(false);
    await mount();
    await user().click(
      screen.getByRole("checkbox", { name: "Select Title 2" }),
    );
    await user().click(
      screen.getByRole("button", { name: "Delete 1 selected video" }),
    );
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    flip(true);
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(
      (
        screen.getByRole("checkbox", {
          name: "Select Title 2",
        }) as HTMLInputElement
      ).checked,
    ).toBe(true);
    expect(screen.getByRole("button", { name: "Confirm delete" })).toBeTruthy();
    flip(false);
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(
      (
        screen.getByRole("checkbox", {
          name: "Select Title 2",
        }) as HTMLInputElement
      ).checked,
    ).toBe(true);
    expect(screen.getByRole("button", { name: "Confirm delete" })).toBeTruthy();
    expect(document.body.contains(document.activeElement)).toBe(true);
  });
});

describe("wide: the table", () => {
  it("has the six headers with aria-sort on the primary one, no list items, and a focusable region", async () => {
    stubWidth(true);
    await mount();
    expect(
      screen.getAllByRole("columnheader").map((h) => h.textContent),
    ).toEqual([
      "Select",
      "Title",
      "Channel",
      "Published ↓",
      "Status",
      "Transcript",
    ]);
    expect(
      screen
        .getByRole("columnheader", { name: /Published/ })
        .getAttribute("aria-sort"),
    ).toBe("descending");
    expect(cards()).toHaveLength(0);
    expect(screen.queryByRole("group", { name: "Sort" })).toBeNull();
    expect(region().getAttribute("tabindex")).toBe("0");
    for (const name of SORT_NAMES)
      expect(screen.getAllByRole("button", { name })).toHaveLength(1);
  });

  it("without matchMedia it is the table", async () => {
    await mount();
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(cards()).toHaveLength(0);
  });
});
