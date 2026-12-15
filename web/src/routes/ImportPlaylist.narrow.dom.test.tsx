import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { NARROW_LAYOUT_QUERY } from "../lib/useMediaQuery";
import { setupUser } from "../test/user";
import { routes } from "./index";

// #466 item 5: the playlist listing is a table from 640 px up and stacked cards below.
const user = setupUser();
const PL = "https://www.youtube.com/playlist?list=PLabcdefghijkl";

const json = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

const entries = [
  { video_id: "Ab_-123xyZ0", title: "One", known: false, status: null },
  { video_id: "dQw4w9WgXcQ", title: "Two", known: true, status: "done" },
  { video_id: "aaaaaaaaaaa", title: "Three", known: true, status: "deleted" },
];

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/api/playlists/resolve")
        return Promise.resolve(
          json({
            playlist_id: "PLabcdefghijkl",
            title: "My list",
            total_count: entries.length,
            truncated: false,
            entries: entries.map((e, i) => ({
              position: i + 1,
              video_id: e.video_id,
              title: e.title,
              url: `https://www.youtube.com/watch?v=${e.video_id}`,
              known: e.known,
              processing_status: e.status,
            })),
          }),
        );
      return Promise.resolve(
        json({ items: [], total: 0, offset: 0, limit: 50 }),
      );
    }),
  );
});

/** Stubs matchMedia for the 640 px query; the returned function flips it and fires the change event. */
function stubWidth(wide: boolean) {
  const listeners = new Set<() => void>();
  const mq = {
    matches: wide,
    addEventListener: (_: string, l: () => void) => listeners.add(l),
    removeEventListener: (_: string, l: () => void) => listeners.delete(l),
  };
  vi.stubGlobal("matchMedia", (q: string) => {
    // Any other query (reduced motion, ...) does not match.
    return q === NARROW_LAYOUT_QUERY ? mq : { ...mq, matches: false };
  });
  return (next: boolean) => {
    mq.matches = next;
    act(() => listeners.forEach((l) => l()));
  };
}

async function load() {
  const router = createMemoryRouter(routes, {
    initialEntries: ["/playlists/import"],
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await user.type(
    screen.getByRole("textbox", { name: "YouTube playlist URL" }),
    PL,
  );
  await user.click(screen.getByRole("button", { name: "Show videos" }));
  await screen.findByRole("heading", { name: "My list" });
}

const region = () => screen.getByRole("region", { name: "Playlist videos" });
const cards = () => within(region()).queryAllByRole("listitem");

describe("narrow: cards", () => {
  it("has no table, header or row; one list item per video; no tabindex on the region", async () => {
    stubWidth(false);
    await load();
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(screen.queryAllByRole("columnheader")).toHaveLength(0);
    expect(screen.queryAllByRole("row")).toHaveLength(0);
    expect(cards()).toHaveLength(3);
    expect(region().hasAttribute("tabindex")).toBe(false);
  });

  it("has the checkbox and title link once each with the table's names, and a Status fact", async () => {
    stubWidth(false);
    await load();
    const [one, two, three] = cards() as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    expect(
      within(one).getByRole("checkbox", { name: "Select One" }),
    ).toBeTruthy();
    expect(
      within(one).getByRole("link", { name: "One" }).getAttribute("href"),
    ).toBe("https://www.youtube.com/watch?v=Ab_-123xyZ0");
    expect(
      Array.from(one.querySelectorAll("dt")).map((e) => e.textContent),
    ).toEqual(["Status"]);
    expect(within(one).getByText("New")).toBeTruthy();
    expect(
      (within(two).getByRole("checkbox") as HTMLInputElement).disabled,
    ).toBe(true);
    expect(two.className).toContain("catalog-row--known");
    // A deleted video has no link and says how to bring it back.
    expect(within(three).queryByRole("link")).toBeNull();
    expect(three.textContent).toContain(
      "Deleted · restore it from Recently deleted",
    );
  });

  it("a selection survives crossing 640 px both ways", async () => {
    const flip = stubWidth(false);
    await load();
    await user.click(screen.getByRole("checkbox", { name: "Select One" }));
    expect(screen.getByText("1 selected")).toBeTruthy();
    flip(true);
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(
      (screen.getByRole("checkbox", { name: "Select One" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    flip(false);
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(
      (screen.getByRole("checkbox", { name: "Select One" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    expect(screen.getByText("1 selected")).toBeTruthy();
  });
});

describe("wide: the table", () => {
  it("has the caption and three headers, no list items, and a focusable labelled region", async () => {
    stubWidth(true);
    await load();
    expect(
      screen.getAllByRole("columnheader").map((h) => h.textContent),
    ).toEqual(["Select", "Title", "Status"]);
    expect(
      screen.getByRole("table", { name: "Playlist videos, in playlist order" }),
    ).toBeTruthy();
    expect(cards()).toHaveLength(0);
    expect(region().getAttribute("tabindex")).toBe("0");
  });

  it("without matchMedia it is the table", async () => {
    await load();
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(cards()).toHaveLength(0);
  });
});
