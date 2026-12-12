import { expect, test } from "./fixtures/offline.ts";

// #447: the Channels page. Offline: /api/** is stubbed with page.route, the logo
// route answers a tiny PNG.
const A = "UC" + "a".repeat(22);
const B = "UC" + "b".repeat(22);
const C = "UC" + "c".repeat(22);
const D = "UC" + "d".repeat(22);
const LONG = "Long title with many words ".repeat(8).slice(0, 200);
const UNBROKEN = "W".repeat(60);

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

interface Row {
  channel_id: string;
  title: string | null;
  active: boolean;
  video_count: number;
  has_logo: boolean;
  youtube_video_count: number | null;
  youtube_checked_at: string | null;
}

const base = { added_at: "2026-09-01T00:00:00Z", decoded_count: 1 };

test.describe("channels page", () => {
  let rows: Row[];
  let requests: { method: string; path: string }[];

  test.beforeEach(async ({ page }) => {
    requests = [];
    rows = [
      {
        channel_id: A,
        title: "Alpha",
        active: true,
        video_count: 2,
        has_logo: true,
        youtube_video_count: 40,
        youtube_checked_at: "2026-09-02T10:00:00Z",
      },
      {
        channel_id: B,
        title: LONG,
        active: true,
        video_count: 0,
        has_logo: false,
        youtube_video_count: null,
        youtube_checked_at: null,
      },
      {
        channel_id: C,
        title: UNBROKEN,
        active: false,
        video_count: 1,
        has_logo: false,
        youtube_video_count: 0,
        youtube_checked_at: "2026-09-02T10:00:00Z",
      },
      {
        channel_id: D,
        title: null,
        active: true,
        video_count: 3,
        has_logo: true,
        youtube_video_count: 9,
        youtube_checked_at: "2026-09-03T10:00:00Z",
      },
    ];
    await page.route("**/api/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const method = request.method();
      requests.push({ method, path });
      const fulfil = (body: unknown, status = 200) =>
        route.fulfill({
          status,
          contentType: "application/json",
          body: JSON.stringify(body),
        });
      if (path.endsWith("/logo"))
        return route.fulfill({
          status: 200,
          contentType: "image/png",
          body: PNG,
        });
      if (path === "/api/channels" && method === "GET")
        return fulfil({
          items: rows.map((r) => ({ ...base, ...r })),
          total: rows.length,
          offset: 0,
          limit: 200,
        });
      const id = /^\/api\/channels\/(UC[\w-]{22})/.exec(path)?.[1];
      if (id !== undefined && path.endsWith("/unfollow") && method === "POST") {
        rows = rows.map((r) =>
          r.channel_id === id ? { ...r, active: false } : r,
        );
        return fulfil({
          channel_id: id,
          active: false,
          changed: true,
          backfill: null,
        });
      }
      if (id !== undefined && method === "DELETE") {
        const gone = rows.find((r) => r.channel_id === id);
        rows = rows.filter((r) => r.channel_id !== id);
        return fulfil({
          channel_id: id,
          deleted_videos: gone?.video_count ?? 0,
          cancelled_backfill: null,
        });
      }
      if (path.endsWith("/catalog/discover") || path.endsWith("/catalog"))
        return fulfil({ channel_id: A, limit: 50, total_count: 0, items: [] });
      if (id !== undefined && method === "GET")
        return fulfil({
          ...base,
          channel_id: id,
          title: "Alpha",
          active: true,
          monitor_from: base.added_at,
          video_count: 2,
        });
      return fulfil({ items: [], total: 0, offset: 0, limit: 50 });
    });
  });

  test("lists the channels, followed first, and Open goes to the catalog", async ({
    page,
  }) => {
    await page.goto("/channels");
    await expect(
      page.getByRole("heading", { level: 1, name: "Channels" }),
    ).toBeVisible();
    const items = page
      .getByRole("list", { name: "Channels" })
      .getByRole("listitem");
    await expect(items).toHaveCount(4);
    await expect(items.last()).toContainText(UNBROKEN);
    await expect(items.last()).toContainText("Not followed");
    await expect(
      page.getByRole("link", { name: "Channels", exact: true }),
    ).toHaveAttribute("aria-current", "page");
    await expect(
      page.getByRole("link", { name: "Add channel" }).first(),
    ).not.toHaveAttribute("aria-current", "page");
    await expect(items.first().locator("img")).toHaveAttribute(
      "src",
      `/api/channels/${A}/logo`,
    );

    await page.getByRole("link", { name: "Open Alpha" }).click();
    await expect(page).toHaveURL(new RegExp(`/channels/${A}/catalog$`));
    await expect(
      page.getByRole("heading", { level: 1, name: "Channel catalog" }),
    ).toBeVisible();
  });

  test("unfollows with the keyboard only", async ({ page }) => {
    await page.goto("/channels");
    await page.getByRole("button", { name: "Unfollow Alpha" }).focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "Keep following" }),
    ).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(
      page.getByRole("button", { name: "Confirm unfollow" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");

    await expect(
      page.getByText("Channel unfollowed", { exact: true }),
    ).toBeFocused();
    await expect(
      page.getByRole("button", { name: "Follow Alpha" }),
    ).toBeVisible();
    expect(
      requests.filter(
        (r) => r.method === "POST" && r.path.endsWith("/unfollow"),
      ),
    ).toEqual([{ method: "POST", path: `/api/channels/${A}/unfollow` }]);
  });

  test("deletes with the keyboard only and stays on the page", async ({
    page,
  }) => {
    await page.goto("/channels");
    await page.getByRole("button", { name: "Delete Alpha" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(
      page.getByRole("button", { name: "Confirm delete" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");

    await expect(
      page.getByText("Channel deleted · 2 videos removed", { exact: true }),
    ).toBeFocused();
    await expect(page).toHaveURL(/\/channels$/);
    await expect(
      page.getByRole("list", { name: "Channels" }).getByRole("listitem"),
    ).toHaveCount(3);
    expect(requests.filter((r) => r.method === "DELETE")).toHaveLength(1);
  });

  test("searches, filters and sorts with the keyboard, and the URL keeps the view", async ({
    page,
  }) => {
    await page.goto("/channels");
    const items = page
      .getByRole("list", { name: "Channels" })
      .getByRole("listitem");
    await expect(items).toHaveCount(4);
    const listCalls = () =>
      requests.filter((r) => r.method === "GET" && r.path === "/api/channels")
        .length;
    const before = listCalls();

    await page.getByLabel("Search channels").focus();
    await page.keyboard.type("l");
    await expect(items).toHaveCount(2);
    await expect(page.getByText("2 of 4 channels match")).toBeVisible();

    await page.keyboard.press("Tab");
    await expect(page.getByLabel("Show")).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(page).toHaveURL(/\?q=l&followed=yes$/);

    await page.keyboard.press("Tab");
    await expect(page.getByLabel("Sort by")).toBeFocused();
    await page.keyboard.type("Ti");
    await expect(page).toHaveURL(/\?q=l&followed=yes&sort=title$/);
    await expect(items.first()).toContainText("Alpha");

    await page.keyboard.press("Tab");
    await expect(page.getByLabel("Order")).toBeFocused();
    await page.keyboard.press("ArrowDown");
    await expect(page).toHaveURL(/\?q=l&followed=yes&sort=title&order=desc$/);
    await expect(items.first()).toContainText("Long title");
    await expect(items.last()).toContainText("Alpha");
    expect(listCalls()).toBe(before);

    await page.reload();
    await expect(items).toHaveCount(2);
    await expect(items.first()).toContainText("Long title");
    await expect(page.getByLabel("Search channels")).toHaveValue("l");
    await expect(page.getByLabel("Order")).toHaveValue("desc");

    await page.goBack();
    await expect(page).toHaveURL(/\?q=l&followed=yes&sort=title$/);
    await expect(items.first()).toContainText("Alpha");
  });

  for (const scheme of ["light", "dark"] as const) {
    test(`does not scroll sideways at 360 px with all four controls, ${scheme} theme`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width: 360, height: 800 });
      await page.goto("/channels?sort=added&q=" + "w".repeat(100));
      await expect(page.getByLabel("Order")).toBeVisible();
      await page.getByLabel("Search channels").fill("x".repeat(200));
      await expect(page.getByLabel("Search channels")).toHaveValue(
        "x".repeat(100),
      );
      expect(
        await page.evaluate(
          () =>
            document.documentElement.scrollWidth <=
            document.documentElement.clientWidth,
        ),
      ).toBe(true);
    });
  }

  for (const scheme of ["light", "dark"] as const) {
    for (const [width, label] of [
      [360, "360 px"],
      [640, "200 % zoom on 1280 px"],
    ] as const) {
      test(`does not scroll sideways at ${label}, ${scheme} theme`, async ({
        page,
      }) => {
        await page.emulateMedia({ colorScheme: scheme });
        await page.setViewportSize({ width, height: 800 });
        await page.goto("/channels");
        await expect(
          page.getByRole("list", { name: "Channels" }).getByRole("listitem"),
        ).toHaveCount(4);
        await page.getByRole("button", { name: `Delete ${LONG}` }).click();
        const noScroll = () =>
          page.evaluate(
            () =>
              document.documentElement.scrollWidth <=
              document.documentElement.clientWidth,
          );
        expect(await noScroll()).toBe(true);
        await page.getByRole("button", { name: "Cancel" }).click();
        await page.getByRole("button", { name: `Delete ${UNBROKEN}` }).click();
        expect(await noScroll()).toBe(true);
      });
    }
  }
});
