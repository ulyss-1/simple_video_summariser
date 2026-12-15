import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChannelItem } from "../hooks/useChannels";
import { CHANNEL_NAME_QUERY_KEYS } from "../hooks/useRenameChannel";
import { setupUser } from "../test/user";
import { routes } from "./index";

// #449: the inline edit of a channel's own name on the Channels page. `fetch` is a small
// stateful fake of the API (2 or 3 channels): PATCH changes what the list returns.

const uc = (c: string) => "UC" + c.repeat(22);
const A = uc("a");
const B = uc("b");

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function channel(id: string, over: Partial<ChannelItem> = {}): ChannelItem {
  const yt = `Channel ${id.slice(2, 3)}`;
  return {
    channel_id: id,
    title: yt,
    youtube_title: yt,
    custom_title: null,
    active: true,
    added_at: "2026-09-01T23:30:00Z",
    video_count: 3,
    decoded_count: 2,
    has_logo: false,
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
let patch: (
  id: string,
  body: { custom_title: string | null },
) => Response | Promise<Response>;

const sorted = () =>
  [...rows].sort((x, y) => (x.title ?? "").localeCompare(y.title ?? ""));

beforeEach(() => {
  calls = [];
  rows = [channel(A)];
  patch = (id, body) => {
    rows = rows.map((r) =>
      r.channel_id === id
        ? {
            ...r,
            custom_title: body.custom_title,
            title: body.custom_title ?? r.youtube_title,
          }
        : r,
    );
    const row = rows.find((r) => r.channel_id === id)!;
    return json({
      channel_id: id,
      title: row.title,
      youtube_title: row.youtube_title,
      custom_title: row.custom_title,
      active: row.active,
      monitor_from: "2026-09-01T00:00:00Z",
      added_at: row.added_at,
      handle: row.handle,
      video_count: row.video_count,
    });
  };
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init: RequestInit = {}) => {
      const path = new URL(String(input), "http://localhost").pathname;
      const method = (init.method ?? "GET").toUpperCase();
      const body =
        typeof init.body === "string"
          ? (JSON.parse(init.body) as unknown)
          : null;
      calls.push({ method, path, body });
      if (method === "GET" && path === "/api/channels")
        return Promise.resolve(
          json({ items: sorted(), total: rows.length, offset: 0, limit: 200 }),
        );
      if (method === "PATCH")
        return Promise.resolve(
          patch(
            path.split("/")[3] ?? "",
            body as { custom_title: string | null },
          ),
        );
      throw new Error(`unexpected request: ${method} ${path}`);
    }),
  );
});

function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createMemoryRouter(routes, { initialEntries: ["/channels"] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return client;
}

const patches = () => calls.filter((c) => c.method === "PATCH");
const rowOf = (title: string) =>
  within(screen.getByRole("list", { name: "Channels" }))
    .getAllByRole("listitem")
    .find((li) => within(li).queryByText(title, { selector: "strong" }))!;
const status = () => document.querySelector<HTMLElement>(".channels__status")!;
const editButton = (title: string) =>
  screen.getByRole("button", { name: `Edit name of ${title}` });
const input = () => screen.getByRole("textbox", { name: "Channel name" });

async function loaded() {
  await screen.findByRole("list", { name: "Channels" });
}

async function open(title = "Channel a") {
  await loaded();
  await setupUser().click(editButton(title));
}

describe("opening the edit form", () => {
  it("replaces the title with a labelled input holding the custom name, focused", async () => {
    rows = [channel(A, { custom_title: "Mine", title: "Mine" })];
    mount();
    await open("Mine");

    const field = input() as HTMLInputElement;
    expect(field.type).toBe("text");
    expect(field.value).toBe("Mine");
    expect(field.placeholder).toBe("Channel a");
    expect(field.maxLength).toBe(100);
    expect(field.getAttribute("autocomplete")).toBe("off");
    expect(document.activeElement).toBe(field);
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(
      within(screen.getByRole("list", { name: "Channels" })).queryByText(
        "Mine",
        {
          selector: "strong",
        },
      ),
    ).toBeNull();
  });

  it("starts empty with the channel ID as placeholder when there is no YouTube title", async () => {
    rows = [channel(A, { title: null, youtube_title: null })];
    mount();
    await loaded();
    await setupUser().click(editButton(A));

    expect((input() as HTMLInputElement).value).toBe("");
    expect((input() as HTMLInputElement).placeholder).toBe(A);
  });

  it("keeps one row in edit mode: opening another drops the first draft", async () => {
    rows = [channel(A), channel(B)];
    mount();
    await open("Channel a");
    const u = setupUser();
    await u.type(input(), "draft");

    await u.click(editButton("Channel b"));

    expect(
      screen.getAllByRole("textbox", { name: "Channel name" }),
    ).toHaveLength(1);
    expect((input() as HTMLInputElement).value).toBe("");
    expect(within(rowOf("Channel a")).queryByRole("textbox")).toBeNull();
    expect(patches()).toHaveLength(0);
  });

  it("keeps the handle visible while the name is edited", async () => {
    rows = [channel(A, { handle: "@Chan.A" })];
    mount();
    await loaded();

    await setupUser().click(editButton("Channel a"));

    expect(input()).toBeTruthy();
    expect(screen.getByText("@Chan.A")).toBeTruthy();
  });

  it("has an Edit name button of at least the touch target with a text label", async () => {
    mount();
    await loaded();

    expect(editButton("Channel a").textContent).toBe("Edit name");
    expect(editButton("Channel a").className).toContain("btn");
  });
});

describe("saving", () => {
  it("sends one PATCH with the trimmed name and reports it on the focused status line", async () => {
    mount();
    await open();
    const u = setupUser();
    await u.type(input(), "  My Name  ");

    await u.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(status().textContent).toBe("Renamed to My Name"),
    );
    expect(patches()).toEqual([
      {
        method: "PATCH",
        path: `/api/channels/${A}`,
        body: { custom_title: "My Name" },
      },
    ]);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(rowOf("My Name")).toBeTruthy();
    expect(document.activeElement).toBe(status());
    expect(status().getAttribute("aria-live")).toBe("polite");
  });

  it("saves on Enter", async () => {
    mount();
    await open();
    const u = setupUser();
    await u.type(input(), "Via Enter{Enter}");

    await waitFor(() =>
      expect(status().textContent).toBe("Renamed to Via Enter"),
    );
    expect(patches()).toHaveLength(1);
  });

  it("sends null for a blank input", async () => {
    rows = [channel(A, { custom_title: "Mine", title: "Mine" })];
    mount();
    await open("Mine");
    const u = setupUser();
    await u.clear(input());
    await u.type(input(), "   ");

    await u.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(status().textContent).toBe("Name reset to Channel a"),
    );
    expect(patches()[0]?.body).toEqual({ custom_title: null });
  });

  it("sends nothing for an unchanged name and returns focus to Edit name", async () => {
    rows = [channel(A, { custom_title: "Mine", title: "Mine" })];
    mount();
    await open("Mine");

    await setupUser().type(input(), "{Enter}");

    expect(patches()).toHaveLength(0);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(document.activeElement).toBe(editButton("Mine"));
  });

  it("sends nothing for two empties either", async () => {
    mount();
    await open();

    await setupUser().click(screen.getByRole("button", { name: "Save" }));

    expect(patches()).toHaveLength(0);
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("disables the form while the request runs and sends only one request", async () => {
    let release!: (r: Response) => void;
    const first = patch;
    patch = (id, body) => {
      const response = first(id, body);
      return new Promise<Response>((resolve) => {
        release = () => resolve(response);
      }) as unknown as Response;
    };
    mount();
    await open();
    const u = setupUser();
    await u.type(input(), "Slow");
    await u.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect((input() as HTMLInputElement).disabled).toBe(true),
    );
    expect(
      (screen.getByRole("button", { name: "Save" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(
      (screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    await u.click(screen.getByRole("button", { name: "Save" }));
    expect(patches()).toHaveLength(1);

    release(json({}));
    await waitFor(() => expect(status().textContent).toBe("Renamed to Slow"));
    expect(patches()).toHaveLength(1);
  });

  it("moves the row when the new name sorts elsewhere, and the focus lands on the status line", async () => {
    rows = [channel(A), channel(B)];
    mount();
    await open("Channel a");
    await setupUser().type(input(), "Zed{Enter}");

    await waitFor(() => expect(status().textContent).toBe("Renamed to Zed"));
    const titles = within(screen.getByRole("list", { name: "Channels" }))
      .getAllByRole("listitem")
      .map((li) => li.querySelector("strong")?.textContent);
    expect(titles).toEqual(["Channel b", "Zed"]);
    expect(document.activeElement).toBe(status());
  });
});

describe("cancelling", () => {
  it("closes with Cancel, sends nothing and focuses Edit name", async () => {
    mount();
    await open();
    const u = setupUser();
    await u.type(input(), "draft");

    await u.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("textbox")).toBeNull();
    expect(patches()).toHaveLength(0);
    expect(document.activeElement).toBe(editButton("Channel a"));
    await u.click(editButton("Channel a"));
    expect((input() as HTMLInputElement).value).toBe("");
  });

  it("closes with Escape", async () => {
    mount();
    await open();

    await setupUser().keyboard("{Escape}");

    expect(screen.queryByRole("textbox")).toBeNull();
    expect(patches()).toHaveLength(0);
    expect(document.activeElement).toBe(editButton("Channel a"));
  });
});

describe("a failed save", () => {
  it.each([
    [422, "The name is invalid."],
    [404, "This channel no longer exists."],
    [503, "The database is unavailable. Try again shortly."],
    [500, "Could not save the name."],
  ])(
    "a %i shows a fixed alert, keeps the form and the draft",
    async (code, text) => {
      patch = () => json({ detail: "SECRET server text" }, code);
      mount();
      await open();
      const u = setupUser();
      await u.type(input(), "Keep me");
      await u.click(screen.getByRole("button", { name: "Save" }));

      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toBe(text);
      expect(alert.textContent).not.toContain("SECRET");
      expect((input() as HTMLInputElement).value).toBe("Keep me");
      expect((input() as HTMLInputElement).disabled).toBe(false);
      expect(status().textContent).toBe("");
    },
  );

  it("treats an answer without the handle key as a failed save", async () => {
    patch = (id) =>
      json({
        channel_id: id,
        title: "X",
        youtube_title: "X",
        custom_title: "X",
        active: true,
        monitor_from: "2026-09-01T00:00:00Z",
        added_at: "2026-09-01T00:00:00Z",
        video_count: 1,
      });
    mount();
    await open();
    const u = setupUser();
    await u.type(input(), "X");
    await u.click(screen.getByRole("button", { name: "Save" }));

    expect((await screen.findByRole("alert")).textContent).toBe(
      "Could not save the name.",
    );
  });
});

describe("a row with a custom name", () => {
  it("shows the YouTube title line and a Reset name button that resets without confirmation", async () => {
    rows = [
      channel(A, {
        custom_title: "Mine",
        title: "Mine",
        youtube_title: "From YouTube",
      }),
    ];
    mount();
    await loaded();
    const row = within(rowOf("Mine"));
    expect(row.getByText("YouTube title: From YouTube")).toBeTruthy();

    await setupUser().click(
      row.getByRole("button", { name: "Reset name of Mine" }),
    );

    await waitFor(() =>
      expect(status().textContent).toBe("Name reset to From YouTube"),
    );
    expect(patches()).toEqual([
      {
        method: "PATCH",
        path: `/api/channels/${A}`,
        body: { custom_title: null },
      },
    ]);
    expect(screen.queryByText(/^YouTube title:/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Reset name/ })).toBeNull();
  });

  it("says only 'Name reset' when there is no YouTube title, and hides the line", async () => {
    rows = [
      channel(A, { custom_title: "Mine", title: "Mine", youtube_title: null }),
    ];
    mount();
    await loaded();
    expect(screen.queryByText(/^YouTube title:/)).toBeNull();

    await setupUser().click(
      screen.getByRole("button", { name: "Reset name of Mine" }),
    );

    await waitFor(() => expect(status().textContent).toBe("Name reset"));
  });

  it("shows neither the line nor Reset on a row without a custom name", async () => {
    mount();
    await loaded();

    expect(screen.queryByText(/^YouTube title:/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Reset name/ })).toBeNull();
  });
});

describe("the cache and the response shape", () => {
  it("invalidates every query that can show a channel name", async () => {
    const client = mount();
    await open();
    const seeded = CHANNEL_NAME_QUERY_KEYS.filter((k) => k !== "channels").map(
      (k) => [k, "seed"] as const,
    );
    for (const key of seeded) client.setQueryData([...key], { items: [] });
    const u = setupUser();
    await u.type(input(), "Fresh{Enter}");
    await waitFor(() => expect(status().textContent).toBe("Renamed to Fresh"));

    expect([...CHANNEL_NAME_QUERY_KEYS]).toEqual([
      "channels",
      "channel",
      "videos",
      "video",
      "search",
      "deleted-videos",
      "ops",
    ]);
    for (const key of seeded)
      expect(client.getQueryState([...key])?.isInvalidated).toBe(true);
  });

  it.each([
    ["youtube_title", 5],
    ["custom_title", ["x"]],
    ["youtube_title", undefined],
  ])("rejects a list whose %s is %j", async (field, value) => {
    rows = [{ ...channel(A), [field]: value } as ChannelItem];
    mount();

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Could not load the channels.",
    );
  });
});
