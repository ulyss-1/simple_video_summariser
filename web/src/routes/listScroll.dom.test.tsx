import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { routes } from "./index";

// #460: a list control keeps the window scroll position; paging does not.
// jsdom cannot measure scroll, so this guards the mechanism: Shell's
// ScrollRestoration calls window.scrollTo(0, 0) on a navigation unless it
// carries preventScrollReset. The browser spec (e2e/listScroll.spec.ts) is the proof.

const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

const UC = "UC" + "a".repeat(22);
const video = (n: number) => ({
  video_id: `v${String(n).padStart(10, "0")}`,
  title: `Title ${n}`,
  channel_id: UC,
  channel_title: "Chan A",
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
});
const channel = {
  channel_id: UC,
  title: "Chan A",
  youtube_title: "Chan A",
  custom_title: null,
  active: true,
  added_at: "2026-09-01T23:30:00Z",
  video_count: 3,
  decoded_count: 2,
  has_logo: false,
  youtube_video_count: null,
  youtube_checked_at: null,
  handle: null,
};

let scrollTo: ReturnType<typeof vi.fn>;

beforeEach(() => {
  scrollTo = vi.fn();
  vi.spyOn(window, "scrollTo").mockImplementation(scrollTo as never);
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      if (url.pathname.endsWith("/channels")) {
        return Promise.resolve(
          json({ items: [channel], total: 1, offset: 0, limit: 200 }),
        );
      }
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const items = Array.from({ length: 50 }, (_, i) => video(offset + i + 1));
      return Promise.resolve(json({ items, total: 120, offset, limit: 50 }));
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function mount(entry: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, { initialEntries: [entry] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await act(async () => {});
  return router;
}

const toTop = () => scrollTo.mock.calls.filter(([x, y]) => x === 0 && y === 0);

describe("list controls keep the scroll position (#460)", () => {
  it("a Library sort header does not scroll to the top", async () => {
    const router = await mount("/");
    await screen.findByRole("link", { name: "Title 1" });
    scrollTo.mockClear();
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: "Sort by Title ascending" }),
      );
    });
    expect(router.state.location.search).toContain("sort=title");
    expect(toTop()).toHaveLength(0);
  });

  it("a Channels filter does not scroll to the top", async () => {
    const router = await mount("/channels");
    await screen.findByText("Chan A");
    scrollTo.mockClear();
    await act(async () => {
      fireEvent.change(screen.getByRole("searchbox"), {
        target: { value: "Ch" },
      });
    });
    expect(router.state.location.search).toContain("q=Ch");
    expect(toTop()).toHaveLength(0);
  });

  it("Library Next brings the top of the list into view, not the page top", async () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    try {
      const router = await mount("/");
      await screen.findByRole("link", { name: "Title 1" });
      scrollTo.mockClear();
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Next" }));
      });
      expect(router.state.location.search).toContain("page=2");
      expect(scrollIntoView).toHaveBeenCalledTimes(1);
      expect(scrollIntoView.mock.instances[0]).toBe(
        screen.getByRole("status", { name: "Results" }),
      );
      expect(toTop()).toHaveLength(0);
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });
});

// #477: Search paging and submit follow the same rule as the Library.
describe("Search paging and submit show the top of the list (#477)", () => {
  const scrollIntoView = vi.fn();
  const hit = (n: number) => ({
    video_id: `v${String(n).padStart(10, "0")}`,
    title: `Hit ${n}`,
    channel_id: UC,
    channel_title: "Chan A",
    published_at: "2026-09-01T12:00:00Z",
    duration_sec: 60,
    unavailable: null,
    transcript_source: "whisper",
    matched_in: ["transcript"],
    channel_match: null,
    channel_handle_match: null,
    excerpts: [],
  });

  beforeEach(() => {
    scrollIntoView.mockClear();
    Element.prototype.scrollIntoView = scrollIntoView as never;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = new URL(String(input), "http://localhost");
        const offset = Number(url.searchParams.get("offset") ?? 0);
        return Promise.resolve(
          json({
            results: Array.from({ length: 20 }, (_, i) => hit(offset + i + 1)),
            limit: 20,
            offset,
            has_more: true,
          }),
        );
      }),
    );
  });
  afterEach(() => {
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });

  const heading = () => screen.getByRole("heading", { name: "Results" });
  const expectOnceOnHeading = () => {
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.instances[0]).toBe(heading());
    expect(toTop()).toHaveLength(0);
  };
  const submitQuery = async (value: string) => {
    await act(async () => {
      fireEvent.change(screen.getByRole("searchbox"), {
        target: { value },
      });
    });
    await act(async () => {
      fireEvent.submit(screen.getByRole("search"));
    });
  };

  it("Next scrolls once to the Results heading, not the page top, and Back does not scroll again", async () => {
    const router = await mount("/search?q=x");
    await screen.findByRole("link", { name: "Hit 1" });
    scrollTo.mockClear();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Next" }));
    });
    expect(router.state.location.search).toContain("page=2");
    expectOnceOnHeading();
    await act(async () => {
      await router.navigate(-1);
    });
    expect(router.state.location.search).not.toContain("page=2");
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
  });

  it("a submit from a query scrolls once to the Results heading", async () => {
    const router = await mount("/search?q=a");
    await screen.findByRole("link", { name: "Hit 1" });
    scrollTo.mockClear();
    await submitQuery("b");
    expect(router.state.location.search).toBe("?q=b");
    expectOnceOnHeading();
  });

  it("the first submit from idle scrolls once to the heading that the submit mounts", async () => {
    const router = await mount("/search");
    scrollTo.mockClear();
    await submitQuery("b");
    expect(router.state.location.search).toBe("?q=b");
    await screen.findByRole("link", { name: "Hit 1" });
    expectOnceOnHeading();
  });

  it("an unchanged submit scrolls nothing", async () => {
    await mount("/search?q=a");
    await screen.findByRole("link", { name: "Hit 1" });
    scrollTo.mockClear();
    await submitQuery("a");
    expect(scrollIntoView).not.toHaveBeenCalled();
    expect(toTop()).toHaveLength(0);
  });
});
