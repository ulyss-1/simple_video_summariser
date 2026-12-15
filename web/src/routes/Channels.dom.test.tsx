import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChannelItem } from "../hooks/useChannels";
import { setupUser } from "../test/user";
import { routes } from "./index";

// #447: the Channels page. `fetch` is stubbed with a small stateful fake of the
// API: 2 to 5 channels per test, and the actions change what the list returns.

const uc = (c: string) => "UC" + c.repeat(22);
const A = uc("a");
const B = uc("b");
const C = uc("c");

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function channel(id: string, over: Partial<ChannelItem> = {}): ChannelItem {
  return {
    channel_id: id,
    title: `Channel ${id.slice(2, 3)}`,
    youtube_title: `Channel ${id.slice(2, 3)}`,
    custom_title: null,
    active: true,
    added_at: "2026-09-01T23:30:00Z",
    video_count: 3,
    decoded_count: 2,
    has_logo: true,
    youtube_video_count: 40,
    youtube_checked_at: "2026-09-02T10:00:00Z",
    handle: null,
    ...over,
  };
}

interface Call {
  method: string;
  path: string;
  body: unknown;
}

let calls: Call[];
let rows: ChannelItem[];
let total: number | null;
let list: () => Response | Promise<Response>;
let unfollow: (id: string) => Response | Promise<Response>;
let remove: (id: string) => Response | Promise<Response>;
let register: (body: { url: string }) => Response | Promise<Response>;

const idOf = (path: string) =>
  /^\/api\/channels\/(UC[\w-]{22})/.exec(path)?.[1] ?? "";

beforeEach(() => {
  calls = [];
  rows = [channel(A)];
  total = null;
  list = () =>
    json({ items: rows, total: total ?? rows.length, offset: 0, limit: 200 });
  unfollow = (id) => {
    rows = rows.map((r) => (r.channel_id === id ? { ...r, active: false } : r));
    return json({
      channel_id: id,
      active: false,
      changed: true,
      backfill: null,
    });
  };
  remove = (id) => {
    const gone = rows.find((r) => r.channel_id === id);
    rows = rows.filter((r) => r.channel_id !== id);
    return json({
      channel_id: id,
      deleted_videos: gone?.video_count ?? 0,
      cancelled_backfill: null,
    });
  };
  register = (body) => {
    rows = rows.map((r) =>
      r.channel_id === body.url ? { ...r, active: true } : r,
    );
    return json({
      channel_id: body.url,
      active: true,
      added_at: "2026-09-01T00:00:00Z",
      title: null,
    });
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = new URL(String(input), "http://localhost");
      const method = (init.method ?? "GET").toUpperCase();
      const body =
        typeof init.body === "string"
          ? (JSON.parse(init.body) as unknown)
          : null;
      const path = url.pathname;
      calls.push({ method, path, body });
      if (method === "GET" && path === "/api/channels")
        return Promise.resolve(list());
      if (method === "POST" && path === "/api/channels")
        return Promise.resolve(register(body as { url: string }));
      if (method === "POST" && path.endsWith("/unfollow"))
        return Promise.resolve(unfollow(idOf(path)));
      if (method === "DELETE") return Promise.resolve(remove(idOf(path)));
      if (method === "GET" && path === "/api/videos")
        return Promise.resolve(
          json({ items: [], total: 0, offset: 0, limit: 50 }),
        );
      throw new Error(`unexpected request: ${method} ${path}`);
    }),
  );
});

function mount(entry = "/channels") {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, { initialEntries: [entry] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { client, router };
}

const registers = () =>
  calls.filter((c) => c.method === "POST" && c.path === "/api/channels");
const posts = (suffix: string) =>
  calls.filter((c) => c.method === "POST" && c.path.endsWith(suffix));
const names = () =>
  within(screen.getByRole("list", { name: "Channels" })).getAllByRole(
    "listitem",
  );
const rowOf = (title: string) =>
  names().find(
    (li) => within(li).queryByText(title, { selector: "strong" }) !== null,
  )!;
const status = () => document.querySelector<HTMLElement>(".channels__status")!;

async function loaded() {
  await screen.findByRole("list", { name: "Channels" });
}

describe("loading and errors", () => {
  it("shows the loading status, then the list", async () => {
    mount();
    expect(screen.getByRole("status").textContent).toBe("Loading channels…");
    expect(
      screen.getByRole("heading", { level: 1, name: "Channels" }),
    ).toBeTruthy();
    await loaded();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it.each([
    [503, "The database is unavailable. Try again shortly.", true],
    [500, "Could not load the channels.", true],
    [404, "Could not load the channels.", false],
  ])(
    "shows a fixed alert for a %i, and Retry only when it can help",
    async (status, text, retry) => {
      list = () => json({ detail: "SECRET server text" }, status);
      mount();
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toContain(text);
      expect(alert.textContent).not.toContain("SECRET");
      const button = screen.queryByRole("button", { name: "Retry" });
      expect(button !== null).toBe(retry);
      if (button !== null) {
        list = () => json({ items: rows, total: 1, offset: 0, limit: 200 });
        await setupUser().click(button);
        await loaded();
      }
    },
  );

  it("treats a body of the wrong shape as the same error state", async () => {
    list = () =>
      json({ items: [{ channel_id: A }], total: 1, offset: 0, limit: 200 });
    mount();
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Could not load the channels.",
    );
  });

  it.each([
    ["missing", undefined],
    ["a number", 5],
  ])("rejects a channel whose handle is %s", async (_label, bad) => {
    list = () =>
      json({
        items: [{ ...channel(A), handle: bad }],
        total: 1,
        offset: 0,
        limit: 200,
      });
    mount();
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Could not load the channels.",
    );
  });

  it("shows the empty state with the Add channel link and no list", async () => {
    rows = [];
    mount();
    expect(await screen.findByText("No channels yet")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Channels" })).toBeNull();
    const main = within(screen.getByRole("main"));
    expect(main.getAllByRole("link", { name: "Add channel" })).toHaveLength(1);
    expect(
      main.getByRole("link", { name: "Add channel" }).getAttribute("href"),
    ).toBe("/channels/add");
  });
});

describe("the list", () => {
  it("shows every field of an active row", async () => {
    mount();
    await loaded();
    const row = within(rowOf("Channel a"));
    expect(row.getByText("Following")).toBeTruthy();
    expect(
      row.getByText("Added 2026-09-01 · 3 videos in the Library · decoded 2"),
    ).toBeTruthy();
    expect(row.getByText("40 on YouTube, checked 2026-09-02")).toBeTruthy();
    expect(
      row.getByRole("link", { name: "Open Channel a" }).getAttribute("href"),
    ).toBe(`/channels/${A}/catalog`);
    expect(
      row.getByRole("button", { name: "Unfollow Channel a" }),
    ).toBeTruthy();
    expect(row.queryByRole("button", { name: "Follow Channel a" })).toBeNull();
    expect(row.getByRole("button", { name: "Delete Channel a" })).toBeTruthy();
    const img = rowOf("Channel a").querySelector("img")!;
    expect(img.getAttribute("src")).toBe(`/api/channels/${A}/logo`);
    expect(img.getAttribute("alt")).toBe("");
    expect(img.getAttribute("width")).toBe("48");
    expect(img.getAttribute("loading")).toBe("lazy");
  });

  it("shows the handle as a muted line under the title and above the YouTube title", async () => {
    rows = [
      channel(A, {
        handle: "@Veritasium",
        title: "Mine",
        youtube_title: "Channel a",
        custom_title: "Mine",
      }),
      channel(B, { handle: "<b>x</b>" }),
      channel(C),
    ];
    mount();
    await loaded();
    const row = rowOf("Mine");
    const line = within(row).getByText("@Veritasium");
    expect(line.className).toContain("muted");
    expect(row.textContent).not.toContain("Handle");
    const head = row.querySelector(".channel-row__head")!;
    const youtube = within(row).getByText("YouTube title: Channel a");
    expect(head.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(line.compareDocumentPosition(youtube) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Literal text, never markup.
    const literal = within(rowOf("Channel b")).getByText("<b>x</b>");
    expect(literal.querySelector("b")).toBeNull();
    // No handle: no extra element, only the three lines of text.
    expect(rowOf("Channel c").querySelectorAll(".channel-row__body > p")).toHaveLength(2);
  });

  it("every row has a Search this channel link, also for a not-followed row", async () => {
    rows = [channel(A), channel(B, { active: false })];
    mount();
    await loaded();
    for (const [id, title] of [
      [A, "Channel a"],
      [B, "Channel b"],
    ] as const) {
      const link = within(rowOf(title)).getByRole("link", {
        name: `Search this channel: ${title}`,
      });
      expect(link.getAttribute("href")).toBe(`/search?channel=${id}`);
      expect(link.textContent).toBe("Search this channel");
    }
  });

  it("the main-nav Add channel link is separate from the page link", async () => {
    mount();
    await loaded();
    expect(
      within(screen.getByRole("main")).getByRole("link", {
        name: "Add channel",
      }),
    ).toBeTruthy();
  });

  it("shows a placeholder for has_logo false, and after an image error", async () => {
    rows = [channel(A, { has_logo: false }), channel(B)];
    mount();
    await loaded();
    expect(rowOf("Channel a").querySelector("img")).toBeNull();
    const placeholder = rowOf("Channel a").querySelector(
      ".channel-logo--empty",
    )!;
    expect(placeholder.getAttribute("aria-hidden")).toBe("true");
    expect(placeholder.textContent).toBe("");
    const img = rowOf("Channel b").querySelector("img")!;
    fireEvent.error(img);
    expect(rowOf("Channel b").querySelector("img")).toBeNull();
    expect(
      rowOf("Channel b").querySelector(".channel-logo--empty"),
    ).not.toBeNull();
  });

  it('shows "not checked yet" for null youtube fields, and 0 as a number', async () => {
    rows = [
      channel(A, { youtube_video_count: null, youtube_checked_at: null, handle: null }),
      channel(B, {
        youtube_video_count: 0,
        video_count: 0,
        decoded_count: 0,
        title: "Zero",
      }),
    ];
    mount();
    await loaded();
    expect(
      within(rowOf("Channel a")).getByText("not checked yet"),
    ).toBeTruthy();
    expect(
      within(rowOf("Zero")).getByText("0 on YouTube, checked 2026-09-02"),
    ).toBeTruthy();
    expect(
      within(rowOf("Zero")).getByText(
        "Added 2026-09-01 · 0 videos in the Library · decoded 0",
      ),
    ).toBeTruthy();
  });

  it("uses the singular for one video and a space-grouped count", async () => {
    rows = [
      channel(A, { video_count: 1 }),
      channel(B, { video_count: 2500, decoded_count: 1200 }),
    ];
    mount();
    await loaded();
    expect(
      within(rowOf("Channel a")).getByText(/· 1 video in the Library/),
    ).toBeTruthy();
    expect(
      within(rowOf("Channel b")).getByText(
        /· 2 500 videos in the Library · decoded 1 200/,
      ),
    ).toBeTruthy();
  });

  it("shows the long title in full and the channel ID for a null title, as text", async () => {
    const long = "x".repeat(200);
    rows = [
      channel(A, { title: long }),
      channel(B, { title: null }),
      channel(C, { title: "<b>bold</b>" }),
    ];
    mount();
    await loaded();
    expect(
      within(rowOf(long)).getByRole("button", { name: `Delete ${long}` }),
    ).toBeTruthy();
    expect(
      within(rowOf(B)).getByRole("link", { name: `Open ${B}` }),
    ).toBeTruthy();
    expect(document.querySelector("main b")).toBeNull();
  });

  it("puts followed channels first and keeps the API order inside each group", async () => {
    rows = [
      channel(A, { title: "A1", active: false }),
      channel(B, { title: "B1" }),
      channel(C, { title: "C1", active: false }),
      channel(uc("d"), { title: "D1" }),
    ];
    mount();
    await loaded();
    expect(
      names().map((li) => li.querySelector("strong")?.textContent),
    ).toEqual(["B1", "D1", "A1", "C1"]);
    expect(within(rowOf("A1")).getByText("Not followed")).toBeTruthy();
  });

  it('shows "Showing N of T channels" only when the total exceeds the items', async () => {
    rows = [channel(A), channel(B)];
    total = 5;
    mount();
    await loaded();
    expect(screen.getByText("Showing 2 of 5 channels")).toBeTruthy();
  });

  it("does not show the line when everything was received", async () => {
    rows = [channel(A), channel(B)];
    mount();
    await loaded();
    expect(screen.queryByText(/Showing/)).toBeNull();
  });
});

describe("unfollow", () => {
  it("confirms inline, sends one request, announces and moves the row down", async () => {
    rows = [channel(A, { title: "First" }), channel(B, { title: "Second" })];
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow First" }));
    expect(
      screen.getByText(
        "Stop following First? Its 3 videos stay in the Library. New uploads are no longer checked, and an unfinished backfill is cancelled.",
      ),
    ).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Keep following" }),
    );
    expect(posts("/unfollow")).toHaveLength(0);
    await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
    await screen.findByText("Channel unfollowed");
    expect(posts("/unfollow")).toEqual([
      { method: "POST", path: `/api/channels/${A}/unfollow`, body: {} },
    ]);
    expect(document.activeElement).toBe(status());
    expect(status().getAttribute("aria-live")).toBe("polite");
    expect(
      screen.queryByRole("button", { name: "Confirm unfollow" }),
    ).toBeNull();
    await vi.waitFor(() => {
      expect(
        names().map((li) => li.querySelector("strong")?.textContent),
      ).toEqual(["Second", "First"]);
    });
    expect(within(rowOf("First")).getByText("Not followed")).toBeTruthy();
    expect(
      within(rowOf("First")).getByRole("button", { name: "Follow First" }),
    ).toBeTruthy();
  });

  it("adds the backfill note when a backfill was cancelled", async () => {
    unfollow = (id) => {
      rows = rows.map((r) =>
        r.channel_id === id ? { ...r, active: false } : r,
      );
      return json({
        channel_id: id,
        active: false,
        changed: true,
        backfill: { status: "cancelled" },
      });
    };
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow Channel a" }));
    await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
    await screen.findByText("Channel unfollowed · Backfill cancelled");
  });

  it("Escape closes it, sends nothing and returns focus to the opener", async () => {
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow Channel a" }));
    await u.keyboard("{Escape}");
    expect(
      screen.queryByRole("button", { name: "Confirm unfollow" }),
    ).toBeNull();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Unfollow Channel a" }),
    );
    expect(posts("/unfollow")).toHaveLength(0);
  });

  it("Keep following closes it and returns focus to the opener", async () => {
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow Channel a" }));
    await u.click(screen.getByRole("button", { name: "Keep following" }));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Unfollow Channel a" }),
    );
  });

  it("sends one request on a double click and disables the controls while it runs", async () => {
    let release!: () => void;
    unfollow = (id) => {
      const gate = new Promise<void>((resolve) => (release = resolve));
      return gate.then(() => {
        rows = rows.map((r) =>
          r.channel_id === id ? { ...r, active: false } : r,
        );
        return json({
          channel_id: id,
          active: false,
          changed: true,
          backfill: null,
        });
      }) as unknown as Response;
    };
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow Channel a" }));
    await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
    await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
    expect(posts("/unfollow")).toHaveLength(1);
    expect(
      (
        screen.getByRole("button", {
          name: "Keep following",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    expect(
      (
        screen.getByRole("button", {
          name: "Delete Channel a",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
    await act(async () => release());
    await screen.findByText("Channel unfollowed");
    expect(posts("/unfollow")).toHaveLength(1);
  });

  it.each([
    [429, "Too many requests. Try again shortly."],
    [503, "The database is unavailable. Try again shortly."],
    [
      500,
      "Could not unfollow the channel. Check your connection and try again.",
    ],
  ])(
    "keeps the confirmation open with a fixed alert for a %i, and a retry sends again",
    async (code, text) => {
      unfollow = () => json({ detail: "SECRET" }, code);
      const u = setupUser();
      mount();
      await loaded();
      await u.click(screen.getByRole("button", { name: "Unfollow Channel a" }));
      await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toBe(text);
      expect(
        screen.getByRole("button", { name: "Confirm unfollow" }),
      ).toBeTruthy();
      await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
      await vi.waitFor(() => expect(posts("/unfollow")).toHaveLength(2));
    },
  );
});

describe("delete", () => {
  it("confirms, deletes, stays on the page and announces the count", async () => {
    rows = [
      channel(A, { title: "First" }),
      channel(B, { title: "Second", video_count: 7 }),
    ];
    const u = setupUser();
    const { router } = mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Second" }));
    expect(
      screen.getByText(
        /^Delete Second and all 7 of its videos, including videos you added by URL\?/,
      ),
    ).toBeTruthy();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Cancel" }),
    );
    await u.click(screen.getByRole("button", { name: "Confirm delete" }));
    await screen.findByText("Channel deleted · 7 videos removed");
    expect(calls.filter((c) => c.method === "DELETE")).toEqual([
      { method: "DELETE", path: `/api/channels/${B}`, body: null },
    ]);
    expect(document.activeElement).toBe(status());
    expect(router.state.location.pathname).toBe("/channels");
    await vi.waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Delete Second" }),
      ).toBeNull(),
    );
    expect(names()).toHaveLength(1);
  });

  it("uses the short sentence for a channel without videos", async () => {
    rows = [channel(A, { title: "Empty", video_count: 0 })];
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Empty" }));
    expect(
      screen.getByText("Delete Empty? It has no videos in the Library."),
    ).toBeTruthy();
  });

  it("counts a 404 as deleted", async () => {
    remove = () => json({ detail: "gone" }, 404);
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Channel a" }));
    await u.click(screen.getByRole("button", { name: "Confirm delete" }));
    await screen.findByText("Channel deleted");
  });

  it("Escape and Cancel return focus to the Delete button", async () => {
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Channel a" }));
    await u.keyboard("{Escape}");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Delete Channel a" }),
    );
    await u.click(screen.getByRole("button", { name: "Delete Channel a" }));
    await u.click(screen.getByRole("button", { name: "Cancel" }));
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Delete Channel a" }),
    );
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
  });

  it("sends one request on a double click", async () => {
    let release!: () => void;
    remove = (id) => {
      const gate = new Promise<void>((resolve) => (release = resolve));
      return gate.then(() => {
        rows = rows.filter((r) => r.channel_id !== id);
        return json({
          channel_id: id,
          deleted_videos: 3,
          cancelled_backfill: null,
        });
      }) as unknown as Response;
    };
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Channel a" }));
    await u.click(screen.getByRole("button", { name: "Confirm delete" }));
    await u.click(screen.getByRole("button", { name: "Confirm delete" }));
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
    await act(async () => release());
    await screen.findByText("Channel deleted · 3 videos removed");
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1);
  });

  it.each([
    [429, "Too many requests. Try again shortly."],
    [503, "The database is unavailable. Try again shortly."],
    [500, "Could not delete the channel. Check your connection and try again."],
  ])(
    "keeps the confirmation open with a fixed alert for a %i",
    async (code, text) => {
      remove = () => json({ detail: "SECRET" }, code);
      const u = setupUser();
      mount();
      await loaded();
      await u.click(screen.getByRole("button", { name: "Delete Channel a" }));
      await u.click(screen.getByRole("button", { name: "Confirm delete" }));
      expect((await screen.findByRole("alert")).textContent).toBe(text);
      expect(
        screen.getByRole("button", { name: "Confirm delete" }),
      ).toBeTruthy();
      await u.click(screen.getByRole("button", { name: "Confirm delete" }));
      await vi.waitFor(() =>
        expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(2),
      );
    },
  );
});

describe("one confirmation at a time", () => {
  it("opening another replaces the first", async () => {
    rows = [channel(A, { title: "First" }), channel(B, { title: "Second" })];
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow First" }));
    expect(
      screen.getAllByRole("button", { name: "Keep following" }),
    ).toHaveLength(1);
    await u.click(screen.getByRole("button", { name: "Delete Second" }));
    expect(screen.queryByRole("button", { name: "Keep following" })).toBeNull();
    expect(screen.getAllByRole("button", { name: "Cancel" })).toHaveLength(1);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Cancel" }),
    );
    expect(
      (
        screen.getByRole("button", {
          name: "Unfollow First",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });
});

describe("follow", () => {
  it("sends one POST with the channel ID, shows Following…, and moves the row up", async () => {
    rows = [
      channel(A, { title: "Active" }),
      channel(B, { title: "Off", active: false }),
    ];
    let release!: () => void;
    register = (body) => {
      const gate = new Promise<void>((resolve) => (release = resolve));
      return gate.then(() => {
        rows = rows.map((r) =>
          r.channel_id === body.url ? { ...r, active: true } : r,
        );
        return json({
          channel_id: body.url,
          active: true,
          added_at: "2026-09-01T00:00:00Z",
          title: null,
        });
      }) as unknown as Response;
    };
    const u = setupUser();
    const { router } = mount();
    await loaded();
    expect(
      names().map((li) => li.querySelector("strong")?.textContent),
    ).toEqual(["Active", "Off"]);
    await u.click(screen.getByRole("button", { name: "Follow Off" }));
    await u.click(screen.getByRole("button", { name: "Follow Off" }));
    const button = within(rowOf("Off")).getByRole("button", {
      name: "Follow Off",
    }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(button.textContent).toBe("Following…");
    expect(
      (
        within(rowOf("Active")).getByRole("button", {
          name: "Delete Active",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
    await act(async () => release());
    await screen.findByText("Following Off from now on");
    expect(registers()).toEqual([
      { method: "POST", path: "/api/channels", body: { url: B } },
    ]);
    expect(document.activeElement).toBe(status());
    expect(router.state.location.pathname).toBe("/channels");
    await vi.waitFor(() =>
      expect(within(rowOf("Off")).getByText("Following")).toBeTruthy(),
    );
    expect(
      within(rowOf("Off")).getByRole("button", { name: "Unfollow Off" }),
    ).toBeTruthy();
  });

  it("shows the fixed registration error and lets the owner try again", async () => {
    rows = [channel(A, { title: "Off", active: false })];
    register = () => json({ detail: "SECRET" }, 503);
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Follow Off" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(
      "The channel lookup is unavailable. Try again shortly.",
    );
    expect(
      (screen.getByRole("button", { name: "Follow Off" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
    await u.click(screen.getByRole("button", { name: "Follow Off" }));
    await vi.waitFor(() => expect(registers()).toHaveLength(2));
  });
});
describe("search, filter and sort (#448)", () => {
  const D = uc("d");
  const seed = () => {
    rows = [
      channel(A, { title: "Alpha news", video_count: 1, decoded_count: 0 }),
      channel(B, { title: "Bravo", active: false, video_count: 10 }),
      channel(C, { title: "Charlie news", video_count: 5 }),
    ];
  };
  const titles = () =>
    names().map((li) => li.querySelector("strong")!.textContent);
  const listCalls = () =>
    calls.filter((c) => c.method === "GET" && c.path === "/api/channels");
  const form = () => document.querySelector("form.filters");
  const matchLine = () => screen.queryByText(/channels match$/);
  const select = (label: string) =>
    screen.getByLabelText(label) as HTMLSelectElement;
  const clearButtons = () =>
    screen.queryAllByRole("button", { name: "Clear all filters" });

  it("has no form while loading", () => {
    list = () => new Promise<Response>(() => {});
    mount();
    expect(form()).toBeNull();
  });

  it("has no form on an error", async () => {
    list = () => json({ detail: "x" }, 500);
    mount();
    await screen.findByRole("alert");
    expect(form()).toBeNull();
  });

  it("has no form in the No channels yet state", async () => {
    rows = [];
    mount();
    await screen.findByText("No channels yet");
    expect(form()).toBeNull();
  });

  it("shows the default view, with no filter line, Order or Clear", async () => {
    seed();
    mount();
    await loaded();
    expect(titles()).toEqual(["Alpha news", "Charlie news", "Bravo"]);
    expect(screen.getByLabelText("Search channels")).toBeTruthy();
    expect(select("Sort by").value).toBe("");
    expect(screen.queryByLabelText("Order")).toBeNull();
    expect(clearButtons()).toHaveLength(0);
    expect(matchLine()).toBeNull();
    expect(Array.from(select("Show").options).map((o) => o.text)).toEqual([
      "All channels",
      "Following",
      "Not followed",
    ]);
    expect(Array.from(select("Sort by").options).map((o) => o.text)).toEqual([
      "Followed first",
      "Title",
      "Date added",
      "Videos in the Library",
      "Decoded",
    ]);
  });

  it("filters while typing, replacing the history entry, and keeps a space", async () => {
    seed();
    const u = setupUser();
    const { router } = mount();
    await loaded();
    await u.type(screen.getByLabelText("Search channels"), "news ");
    expect(router.state.location.search).toBe("?q=news+");
    expect(titles()).toEqual(["Alpha news", "Charlie news"]);
    expect(screen.getByRole("status").textContent).toBe(
      "2 of 3 channels match",
    );
    // typing replaced: one step back leaves the page, not an earlier letter
    expect(router.state.historyAction).toBe("REPLACE");
    await u.clear(screen.getByLabelText("Search channels"));
    expect(router.state.location.search).toBe("");
    expect(matchLine()).toBeNull();
  });

  it("changes rows and URL with each select, pushing one entry each", async () => {
    seed();
    const u = setupUser();
    const { router } = mount();
    await loaded();
    await u.selectOptions(select("Show"), "Not followed");
    expect(router.state.location.search).toBe("?followed=no");
    expect(titles()).toEqual(["Bravo"]);
    await u.selectOptions(select("Show"), "All channels");
    await u.selectOptions(select("Sort by"), "Videos in the Library");
    expect(router.state.location.search).toBe("?sort=videos");
    expect(titles()).toEqual(["Bravo", "Charlie news", "Alpha news"]);
    expect(select("Order").value).toBe("desc");
    await u.selectOptions(select("Order"), "Ascending");
    expect(router.state.location.search).toBe("?sort=videos&order=asc");
    expect(titles()).toEqual(["Alpha news", "Charlie news", "Bravo"]);
    await u.selectOptions(select("Sort by"), "Title");
    expect(router.state.location.search).toBe("?sort=title");
    await u.selectOptions(select("Sort by"), "Followed first");
    expect(router.state.location.search).toBe("");
    expect(screen.queryByLabelText("Order")).toBeNull();
    await act(() => router.navigate(-1));
    expect(router.state.location.search).toBe("?sort=title");
    expect(select("Sort by").value).toBe("title");
  });

  it("reads the controls from the URL", async () => {
    seed();
    mount("/channels?sort=title&order=desc&followed=yes&q=news");
    await loaded();
    expect(titles()).toEqual(["Charlie news", "Alpha news"]);
    expect(select("Order").value).toBe("desc");
    expect(select("Show").value).toBe("yes");
    expect(
      (screen.getByLabelText("Search channels") as HTMLInputElement).value,
    ).toBe("news");
  });

  it("drops a bad key with replace, keeps the valid ones and never errors", async () => {
    seed();
    const { router } = mount("/channels?sort=bogus&followed=no&order=asc&x=1");
    await loaded();
    await vi.waitFor(() =>
      expect(router.state.location.search).toBe("?followed=no&x=1"),
    );
    expect(router.state.historyAction).toBe("REPLACE");
    expect(titles()).toEqual(["Bravo"]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("lists everything while a bad q is ignored", async () => {
    seed();
    mount("/channels?q=%20%20");
    await loaded();
    expect(titles()).toHaveLength(3);
  });

  it("shows Clear all filters only for q or followed, and it keeps the sort", async () => {
    seed();
    const u = setupUser();
    const { router } = mount("/channels?sort=title");
    await loaded();
    expect(clearButtons()).toHaveLength(0);
    await u.type(screen.getByLabelText("Search channels"), "zzz");
    await u.selectOptions(select("Show"), "Following");
    expect(router.state.location.search).toBe("?q=zzz&followed=yes&sort=title");
    await u.click(clearButtons()[0]!);
    expect(router.state.location.search).toBe("?sort=title");
  });

  it("says nothing matches, with a clear button, and keeps the form", async () => {
    seed();
    const u = setupUser();
    const { router } = mount("/channels?q=zzz");
    await screen.findByText("No channels match these filters");
    expect(screen.queryByRole("list", { name: "Channels" })).toBeNull();
    expect(screen.queryByText("No channels yet")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe(
      "0 of 3 channels match",
    );
    expect(screen.getByLabelText("Search channels")).toBeTruthy();
    expect(clearButtons()).toHaveLength(2);
    await u.click(clearButtons()[1]!);
    expect(router.state.location.search).toBe("");
    expect(titles()).toHaveLength(3);
  });

  it("never renders the URL's text as HTML or in the lines", async () => {
    seed();
    mount("/channels?q=" + encodeURIComponent("<img src=x onerror=alert(1)>"));
    await screen.findByText("No channels match these filters");
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe(
      "0 of 3 channels match",
    );
  });

  it("closes an open confirmation when a control changes", async () => {
    seed();
    const u = setupUser();
    mount();
    await loaded();
    await u.click(screen.getByRole("button", { name: "Delete Alpha news" }));
    expect(screen.getByRole("button", { name: "Confirm delete" })).toBeTruthy();
    await u.selectOptions(select("Sort by"), "Title");
    expect(screen.queryByRole("button", { name: "Confirm delete" })).toBeNull();
    await u.click(screen.getByRole("button", { name: "Unfollow Alpha news" }));
    await u.type(screen.getByLabelText("Search channels"), "a");
    expect(
      screen.queryByRole("button", { name: "Confirm unfollow" }),
    ).toBeNull();
  });

  it("removes an unfollowed row under followed=yes and focuses the status line", async () => {
    seed();
    const u = setupUser();
    mount("/channels?followed=yes");
    await loaded();
    await u.click(screen.getByRole("button", { name: "Unfollow Alpha news" }));
    await u.click(screen.getByRole("button", { name: "Confirm unfollow" }));
    await vi.waitFor(() => expect(titles()).toEqual(["Charlie news"]));
    expect(document.activeElement).toBe(status());
    expect(status().textContent).toBe("Channel unfollowed");
  });

  it("keeps the Showing N of T line beside the match line", async () => {
    seed();
    total = 12;
    mount("/channels?q=news");
    await loaded();
    expect(screen.getByText("Showing 3 of 12 channels")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe(
      "2 of 3 channels match",
    );
  });

  it("makes no new request when a control changes", async () => {
    seed();
    const u = setupUser();
    mount();
    await loaded();
    const before = calls.length;
    await u.type(screen.getByLabelText("Search channels"), "al");
    await u.selectOptions(select("Show"), "Following");
    await u.selectOptions(select("Sort by"), "Decoded");
    expect(calls.length).toBe(before);
    expect(listCalls()).toHaveLength(1);
  });

  it("finds an unnamed channel by its ID", async () => {
    rows = [channel(D, { title: null }), channel(A)];
    mount(`/channels?q=${D.slice(0, 6)}`);
    await loaded();
    expect(titles()).toEqual([D]);
  });
});
