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
  custom_title?: string | null;
  active: boolean;
  video_count: number;
  has_logo: boolean;
  youtube_video_count: number | null;
  youtube_checked_at: string | null;
  handle: string | null;
}

const base = { added_at: "2026-09-01T00:00:00Z", decoded_count: 1 };

// The API's two parts (#449): `title` is the display name, `youtube_title` what YouTube says.
const shown = (r: Row) => ({
  ...base,
  ...r,
  title: r.custom_title ?? r.title,
  youtube_title: r.title,
  custom_title: r.custom_title ?? null,
});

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
        handle: null,
      },
      {
        channel_id: B,
        title: LONG,
        active: true,
        video_count: 0,
        has_logo: false,
        youtube_video_count: null,
        youtube_checked_at: null,
        handle: null,
      },
      {
        channel_id: C,
        title: UNBROKEN,
        active: false,
        video_count: 1,
        has_logo: false,
        youtube_video_count: 0,
        youtube_checked_at: "2026-09-02T10:00:00Z",
        handle: null,
      },
      {
        channel_id: D,
        title: null,
        active: true,
        video_count: 3,
        has_logo: true,
        youtube_video_count: 9,
        youtube_checked_at: "2026-09-03T10:00:00Z",
        handle: null,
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
          items: rows.map(shown),
          total: rows.length,
          offset: 0,
          limit: 200,
        });
      const id = /^\/api\/channels\/(UC[\w-]{22})/.exec(path)?.[1];
      if (id !== undefined && method === "PATCH") {
        const sent = request.postDataJSON() as { custom_title: string | null };
        rows = rows.map((r) =>
          r.channel_id === id ? { ...r, custom_title: sent.custom_title } : r,
        );
        return fulfil({
          ...shown(rows.find((r) => r.channel_id === id)!),
          monitor_from: base.added_at,
          handle: null,
        });
      }
      if (path === "/api/videos" && method === "GET") {
        const alpha = rows.find((r) => r.channel_id === A)!;
        return fulfil({
          items: [
            {
              video_id: "vid00000001",
              title: "A video",
              channel_id: A,
              channel_title: alpha.custom_title ?? alpha.title,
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
            },
          ],
          total: 1,
          offset: 0,
          limit: 50,
        });
      }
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
          handle: null,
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

  test("renames a channel inline, then the Library shows the new name", async ({
    page,
  }) => {
    await page.goto("/channels");
    await page.getByRole("button", { name: "Edit name of Alpha" }).click();
    const field = page.getByRole("textbox", { name: "Channel name" });
    await expect(field).toBeFocused();
    await field.fill("  Zulu  ");
    await page.keyboard.press("Enter");

    await expect(
      page.getByText("Renamed to Zulu", { exact: true }),
    ).toBeFocused();
    await expect(page.getByText("YouTube title: Alpha")).toBeVisible();
    expect(requests.filter((r) => r.method === "PATCH")).toEqual([
      { method: "PATCH", path: `/api/channels/${A}` },
    ]);

    await page.getByRole("link", { name: "Library", exact: true }).click();
    const row = page.getByRole("row", { name: /A video/ });
    await expect(row).toContainText("Zulu");
    await expect(row).not.toContainText("Alpha");
    await page.getByRole("button", { name: /^Filter/ }).click();
    await expect(page.getByRole("checkbox", { name: "Zulu" })).toBeVisible();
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
    // The URL changes before React renders it, and Order exists only once a sort is
    // shown: wait for the control, or the Tab lands on whatever follows Sort by.
    await expect(page.getByLabel("Order")).toBeVisible();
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

  // #476: the handle line under the title. One 61-character handle (`@` + 60 word characters,
  // nothing to break on) beside a channel with no handle.
  const HANDLE = "@" + "h".repeat(30) + "Z".repeat(30);

  for (const scheme of ["light", "dark"] as const) {
    for (const width of [320, 360]) {
      test(`a 61-character handle stays inside its card at ${width} px, ${scheme} theme`, async ({
        page,
      }) => {
        rows[0]!.handle = HANDLE;
        await page.emulateMedia({ colorScheme: scheme });
        await page.setViewportSize({ width, height: 800 });
        await page.goto("/channels");
        const card = page
          .getByRole("list", { name: "Channels" })
          .getByRole("listitem")
          .filter({ hasText: "Alpha" });
        const handle = card.getByText(HANDLE, { exact: true });
        await expect(handle).toBeVisible();
        await expect(card.getByText("Handle")).toHaveCount(0);

        await expect
          .poll(() =>
            page.evaluate(
              () =>
                document.documentElement.scrollWidth -
                document.documentElement.clientWidth,
            ),
          )
          .toBe(0);
        await expect
          .poll(async () => {
            const [outer, inner] = [
              await card.boundingBox(),
              await handle.boundingBox(),
            ];
            if (outer === null || inner === null) return false;
            return (
              inner.x >= outer.x &&
              inner.x + inner.width <= outer.x + outer.width &&
              inner.y >= outer.y &&
              inner.y + inner.height <= outer.y + outer.height
            );
          })
          .toBe(true);

        for (const name of ["Open Alpha", "Unfollow Alpha", "Delete Alpha"]) {
          const control = card.getByRole(name.startsWith("Open") ? "link" : "button", {
            name,
          });
          await expect
            .poll(async () => {
              const box = await control.boundingBox();
              return box !== null && box.height >= 44 && box.width >= 44;
            })
            .toBe(true);
        }
        // A channel with no handle gets no extra line.
        const other = page
          .getByRole("list", { name: "Channels" })
          .getByRole("listitem")
          .filter({ hasText: "Long title" });
        await expect(other.getByText(/^@/)).toHaveCount(0);
      });
    }
  }

  test("finds a channel by its handle typed without the @", async ({ page }) => {
    rows[0]!.handle = "@Veritasium";
    await page.goto("/channels");
    const items = page
      .getByRole("list", { name: "Channels" })
      .getByRole("listitem");
    await expect(items).toHaveCount(4);

    await page.getByLabel("Search channels").fill("veritas");

    await expect(items).toHaveCount(1);
    await expect(items.first()).toContainText("@Veritasium");
    await expect(page.getByText("1 of 4 channels match")).toBeVisible();
  });
});
