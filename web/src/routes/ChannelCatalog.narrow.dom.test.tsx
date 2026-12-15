import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CatalogItem } from "../lib/channelCatalog";
import { NARROW_LAYOUT_QUERY } from "../lib/useMediaQuery";
import { setupUser } from "../test/user";
import { routes } from "./index";

// #466 item 5: the channel catalog is a table from 640 px up and stacked cards below.
const UC = "UC" + "a".repeat(22);
const vid = (n: number) => `v${String(n).padStart(10, "0")}`;
const LONG = "Lorem ipsum dolor sit amet. ".repeat(15).trim();

function item(n: number, over: Partial<CatalogItem> = {}): CatalogItem {
  return {
    video_id: vid(n),
    title: `Title ${n}`,
    url: `https://www.youtube.com/watch?v=${vid(n)}`,
    description: `Description ${n}`,
    published_at: "2026-09-01T02:00:00Z",
    enrichment_state: "done",
    enrichment_error: null,
    known: false,
    processing_status: null,
    ...over,
  };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

let items: CatalogItem[];
let retries: string[];

function stubFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const path = new URL(String(input), "http://localhost").pathname;
      const method = (init.method ?? "GET").toUpperCase();
      const page = {
        channel_id: UC,
        limit: 50,
        total_count: items.length,
        items,
      };
      if (path === `/api/channels/${UC}`)
        return Promise.resolve(
          json({
            channel_id: UC,
            title: "Example channel",
            active: true,
            added_at: "2026-09-01T00:00:00Z",
            monitor_from: "2026-09-01T00:00:00Z",
            handle: null,
            video_count: 2,
          }),
        );
      if (method === "POST" && path.endsWith("/catalog/discover"))
        return Promise.resolve(json(page));
      if (method === "GET" && path.endsWith("/catalog"))
        return Promise.resolve(json(page));
      const retry = /\/catalog\/([^/]+)\/metadata\/retry$/.exec(path);
      if (method === "POST" && retry !== null) {
        retries.push(retry[1] as string);
        return Promise.resolve(
          json(
            { channel_id: UC, video_id: retry[1], enrichment_state: "pending" },
            202,
          ),
        );
      }
      throw new Error(`unexpected request: ${method} ${path}`);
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
    // Any other query (reduced motion, ...) does not match.
    return q === NARROW_LAYOUT_QUERY ? mq : { ...mq, matches: false };
  });
  return (next: boolean) => {
    mq.matches = next;
    act(() => listeners.forEach((l) => l()));
  };
}

async function settle() {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
  }
}

async function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, {
    initialEntries: [`/channels/${UC}/catalog`],
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await settle();
}

const region = () => screen.getByRole("region", { name: "Channel uploads" });
const cards = () => within(region()).queryAllByRole("listitem");
const user = () => setupUser();

beforeEach(() => {
  vi.useFakeTimers();
  retries = [];
  items = [
    item(1, {
      title: "A very long title that goes on and on",
      description: LONG,
    }),
    item(2, { known: true, processing_status: "done" }),
    item(3, {
      enrichment_state: "failed",
      description: null,
      published_at: null,
    }),
    item(4, {
      enrichment_state: "pending",
      description: null,
      published_at: null,
      title: null,
    }),
  ];
  stubFetch();
});

describe("narrow: cards", () => {
  it("has no table, header or row; one list item per upload; no tabindex on the region", async () => {
    stubWidth(false);
    await mount();
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(screen.queryAllByRole("columnheader")).toHaveLength(0);
    expect(screen.queryAllByRole("row")).toHaveLength(0);
    expect(cards()).toHaveLength(4);
    expect(region().hasAttribute("tabindex")).toBe(false);
  });

  it("has every control of the table row once, with the same names, and the labelled facts", async () => {
    stubWidth(false);
    await mount();
    const [first, known, failed, pending] = cards() as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    expect(
      within(first).getByRole("checkbox", {
        name: "Select A very long title that goes on and on",
      }),
    ).toBeTruthy();
    expect(
      within(first)
        .getByRole("link", { name: "A very long title that goes on and on" })
        .getAttribute("href"),
    ).toBe("https://www.youtube.com/watch?v=v0000000001");
    expect(
      Array.from(first.querySelectorAll("dt")).map((e) => e.textContent),
    ).toEqual(["Description", "Published", "Status"]);
    expect(
      within(first).getByRole("button", { name: "Show more" }),
    ).toBeTruthy();
    expect(within(first).getByText("New")).toBeTruthy();
    // A known row: the checkbox is disabled and the state is written out.
    expect(
      (within(known).getByRole("checkbox") as HTMLInputElement).disabled,
    ).toBe(true);
    expect(known.className).toContain("catalog-row--known");
    expect(known.textContent).toContain("Already known");
    // A failed row: the text and the retry button are named as in the table.
    expect(failed.className).toContain("catalog-row--failed");
    expect(within(failed).getByText("Metadata unavailable")).toBeTruthy();
    expect(
      within(failed).getByRole("button", {
        name: "Retry metadata for Title 3",
      }),
    ).toBeTruthy();
    expect(within(pending).getByText("Loading metadata…")).toBeTruthy();
    // An untitled upload is named by its video ID.
    expect(
      within(pending).getByRole("checkbox", { name: `Select ${vid(4)}` }),
    ).toBeTruthy();
  });

  it("retry sends the same request as in the table", async () => {
    stubWidth(false);
    await mount();
    await user().click(
      screen.getByRole("button", { name: "Retry metadata for Title 3" }),
    );
    await settle();
    expect(retries).toEqual([vid(3)]);
  });

  it("a selection and an expanded description survive crossing 640 px both ways", async () => {
    const flip = stubWidth(false);
    await mount();
    await user().click(
      screen.getByRole("checkbox", {
        name: "Select A very long title that goes on and on",
      }),
    );
    await user().click(screen.getByRole("button", { name: "Show more" }));
    expect(
      screen
        .getByRole("button", { name: "Show less" })
        .getAttribute("aria-expanded"),
    ).toBe("true");
    expect(screen.getByText("1 selected")).toBeTruthy();
    flip(true);
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(
      (
        screen.getByRole("checkbox", {
          name: "Select A very long title that goes on and on",
        }) as HTMLInputElement
      ).checked,
    ).toBe(true);
    expect(screen.getByRole("button", { name: "Show less" })).toBeTruthy();
    flip(false);
    expect(within(region()).queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Show less" })).toBeTruthy();
    expect(screen.getByText("1 selected")).toBeTruthy();
    expect(document.body.contains(document.activeElement)).toBe(true);
  });
});

describe("wide: the table", () => {
  it("has the caption and five headers, no list items, and a focusable labelled region", async () => {
    stubWidth(true);
    await mount();
    expect(
      screen.getAllByRole("columnheader").map((h) => h.textContent),
    ).toEqual(["Select", "Title", "Description", "Published", "Status"]);
    expect(
      screen.getByRole("table", { name: "Channel uploads, newest first" }),
    ).toBeTruthy();
    expect(cards()).toHaveLength(0);
    expect(region().getAttribute("tabindex")).toBe("0");
  });

  it("without matchMedia it is the table", async () => {
    await mount();
    expect(within(region()).getByRole("table")).toBeTruthy();
    expect(cards()).toHaveLength(0);
  });
});
