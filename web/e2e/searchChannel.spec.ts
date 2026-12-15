import type { Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #467: GET /search can be restricted to a channel. The Search page shows the
// active channel as a removable chip, and a result's channel name is a link that
// searches inside that channel. Offline: /api/** is stubbed with page.route; each
// result's title carries its channel, so "the list holds only that channel" is
// observable without a sleep.

const A = "UC" + "a".repeat(22);
const B = "UC" + "b".repeat(22);
const UNKNOWN = "UC" + "z".repeat(22);
const LONG_NAME = "L".repeat(100);
const ROWS = 20;

const json = (body: unknown) => ({
  status: 200,
  contentType: "application/json",
  body: JSON.stringify(body),
});

const item = (id: string, title: string) => ({
  channel_id: id,
  title,
  youtube_title: title,
  custom_title: null,
  active: true,
  added_at: "2026-09-01T00:00:00Z",
  video_count: 10,
  decoded_count: 0,
  has_logo: false,
  youtube_video_count: null,
  youtube_checked_at: null,
  handle: null,
});

interface Stub {
  /** The `channel` values of every GET /api/search the page made, in order. */
  seen: string[][];
}

/** Even rows belong to channel A ("Acme Labs"), odd rows to B (a 100-character name). */
async function stubApi(
  page: Page,
  names: { a: string; b: string },
): Promise<Stub> {
  const stub: Stub = { seen: [] };
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/channels") {
      // Slow, so the chip shows the channel ID for a while: the list's top must still
      // end up at the viewport top once the name replaces it and the chip row shrinks.
      await new Promise((r) => setTimeout(r, 300));
      return route.fulfill(
        json({
          items: [item(A, names.a), item(B, names.b)],
          total: 2,
          offset: 0,
          limit: 200,
        }),
      );
    }
    if (url.pathname === "/api/search") {
      const channels = url.searchParams.getAll("channel");
      stub.seen.push(channels);
      const rows = Array.from({ length: ROWS }, (_, i) => ({
        n: i + 1,
        id: i % 2 === 0 ? A : B,
        name: i % 2 === 0 ? names.a : names.b,
      })).filter((r) => channels.length === 0 || channels.includes(r.id));
      return route.fulfill(
        json({
          results: rows.map((r) => ({
            video_id: `v${String(r.n).padStart(10, "0")}`,
            title: `Result ${r.n} of ${r.name.slice(0, 8)}`,
            channel_id: r.id,
            channel_title: r.name,
            published_at: "2026-09-01T12:00:00Z",
            duration_sec: 60,
            unavailable: null,
            transcript_source: "whisper",
            matched_in: ["transcript"],
            channel_match: null,
            channel_handle_match: null,
            excerpts: [
              {
                spans: [
                  { text: "the ", match: false },
                  { text: "x", match: true },
                  { text: " word", match: false },
                ],
                start_sec: null,
              },
            ],
          })),
          has_more: false,
          offset: 0,
          limit: 20,
        }),
      );
    }
    if (url.pathname === `/api/channels/${A}`)
      return route.fulfill(
        json({
          channel_id: A,
          title: names.a,
          active: true,
          added_at: "2026-09-01T00:00:00Z",
          monitor_from: "2026-09-01T00:00:00Z",
          video_count: 10,
        }),
      );
    if (url.pathname.startsWith(`/api/channels/${A}/catalog`))
      return route.fulfill(
        json({ channel_id: A, limit: 50, total_count: 0, items: [] }),
      );
    return route.fulfill({
      status: 404,
      contentType: "application/json",
      body: "{}",
    });
  });
  return stub;
}

const rowTitles = (page: Page) => page.getByRole("heading", { level: 3 });
const chip = (page: Page) =>
  page.getByRole("group", { name: "Active filters" });
const resultsHeading = (page: Page) =>
  page.getByRole("heading", { name: "Results", level: 2 });

// Scroll anchoring off: the page then shows only what the app does to the scroll
// position (the chip row appearing above the list would otherwise be compensated).
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const style = document.createElement("style");
    style.textContent = "html, body { overflow-anchor: none !important; }";
    document.addEventListener("DOMContentLoaded", () =>
      document.head.append(style),
    );
  });
});

const scrollY = (page: Page) => page.evaluate(() => window.scrollY);

async function noHorizontalOverflow(page: Page) {
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    .toBe(true);
}

for (const viewport of [
  { width: 1280, height: 800 },
  { width: 360, height: 800 },
]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test.describe(`${viewport.width}px, ${colorScheme}`, () => {
      test.use({ viewport, colorScheme });

      test("the channel link filters, then the chip removes the filter and keeps the scroll", async ({
        page,
      }) => {
        const stub = await stubApi(page, {
          a: "Acme Labs",
          b: "Initech Custom",
        });
        await page.goto("/search?q=x");
        await expect(rowTitles(page)).toHaveCount(ROWS);

        // Deep in the list: the fifth Acme Labs result.
        const link = page
          .getByRole("listitem")
          .filter({ hasText: "Result 9 of Acme Lab" })
          .getByRole("link", { name: "Acme Labs, search only in this channel" });
        await expect(link).toBeVisible();
        await link.evaluate((el) => {
          window.scrollTo(
            0,
            el.getBoundingClientRect().top + window.scrollY - 100,
          );
        });
        await expect(link).toBeInViewport();
        expect(
          await scrollY(page),
          "the page must be scrolled before the click",
        ).toBeGreaterThan(300);
        await link.click();

        await expect(page).toHaveURL(new RegExp(`/search\\?q=x&channel=${A}$`));
        await expect.poll(() => stub.seen.at(-1)).toEqual([A]);
        await expect(chip(page)).toContainText("Channel: Acme Labs");
        await expect(rowTitles(page)).toHaveCount(ROWS / 2);
        await expect(page.getByText("of Initech")).toHaveCount(0);
        // The new list's top is on screen: the heading sits at the top of the viewport.
        await expect
          .poll(() =>
            resultsHeading(page).evaluate((el) =>
              Math.abs(el.getBoundingClientRect().top) <= 2,
            ),
          )
          .toBe(true);

        // Colours: the chip text and the link are visible and not the background colour.
        const strong = chip(page).locator("strong");
        await expect(strong).toBeVisible();
        const colours = await strong.evaluate((el) => ({
          text: getComputedStyle(el).color,
          bg: getComputedStyle(document.body).backgroundColor,
        }));
        expect(colours.text).not.toBe(colours.bg);
        const firstLink = page
          .getByRole("link", { name: "Acme Labs, search only in this channel" })
          .first();
        await expect(firstLink).toBeVisible();
        await expect
          .poll(async () => {
            const box = await firstLink.boundingBox();
            return box !== null && box.width >= 44 && box.height >= 44;
          })
          .toBe(true);
        const linkText = await firstLink.evaluate(
          (el) => getComputedStyle(el).color,
        );
        expect(linkText).not.toBe(colours.bg);

        // The chip's remove button is a 44x44 target.
        const remove = chip(page).getByRole("button", {
          name: "Remove channel filter: Acme Labs",
        });
        const removeBox = await remove.boundingBox();
        expect(
          removeBox && removeBox.width >= 44 && removeBox.height >= 44,
        ).toBe(true);

        // Removing the chip from a scrolled page keeps the position.
        await remove.evaluate((el) => {
          window.scrollTo(
            0,
            Math.max(0, el.getBoundingClientRect().top + window.scrollY - 60),
          );
        });
        const before = await scrollY(page);
        expect(before).toBeGreaterThan(100);
        await expect(remove).toBeInViewport();
        await remove.click();
        await expect(page).toHaveURL(/\/search\?q=x$/);
        await expect.poll(() => stub.seen.at(-1)).toEqual([]);
        await expect(rowTitles(page)).toHaveCount(ROWS);
        await expect(chip(page)).toHaveCount(0);
        await page.evaluate(
          () =>
            new Promise((r) =>
              requestAnimationFrame(() => requestAnimationFrame(r)),
            ),
        );
        expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
        await expect(resultsHeading(page)).toBeFocused();
      });

      test("a long channel name and three chips never scroll the page sideways", async ({
        page,
      }) => {
        await stubApi(page, { a: "TED", b: LONG_NAME });
        await page.goto(
          `/search?q=x&channel=${B}&channel=${A}&channel=${UNKNOWN}`,
        );
        await expect(chip(page).getByRole("button")).toHaveCount(3);
        await expect(chip(page)).toContainText(`Channel: ${LONG_NAME}`);
        await expect(rowTitles(page).first()).toBeVisible();
        await noHorizontalOverflow(page);
        // A short name ("TED") is still a 44x44 target.
        const short = page
          .getByRole("link", { name: "TED, search only in this channel" })
          .first();
        await expect
          .poll(async () => {
            const box = await short.boundingBox();
            return box !== null && box.width >= 44 && box.height >= 44;
          })
          .toBe(true);
        for (const button of await chip(page).getByRole("button").all()) {
          const box = await button.boundingBox();
          expect(box && box.width >= 44 && box.height >= 44).toBe(true);
        }
      });
    });
  }
}

test.describe("deep links", () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test("an unknown channel shows its ID and the empty state; Search all channels restores the list", async ({
    page,
  }) => {
    const stub = await stubApi(page, { a: "Acme Labs", b: "Initech Custom" });
    await page.goto(`/search?q=x&channel=${UNKNOWN}`);
    await expect(chip(page)).toContainText(`Channel: ${UNKNOWN}`);
    await expect(page.getByRole("status")).toHaveText(
      `No matches in ${UNKNOWN}`,
    );
    await expect.poll(() => stub.seen.at(-1)).toEqual([UNKNOWN]);
    await page.getByRole("button", { name: "Search all channels" }).click();
    await expect(page).toHaveURL(/\/search\?q=x$/);
    await expect(rowTitles(page)).toHaveCount(ROWS);
    await expect(chip(page)).toHaveCount(0);
  });

  test("a bad channel is corrected with replace and the unfiltered search runs", async ({
    page,
  }) => {
    const stub = await stubApi(page, { a: "Acme Labs", b: "Initech Custom" });
    await page.goto("/search?q=first");
    await expect(rowTitles(page)).toHaveCount(ROWS);
    await page.goto("/search?q=x&channel=bad");
    await expect(page).toHaveURL(/\/search\?q=x$/);
    await expect(rowTitles(page)).toHaveCount(ROWS);
    expect(stub.seen.every((channels) => channels.length === 0)).toBe(true);
    // Back does not return to the bad URL.
    await page.goBack();
    await expect(page).toHaveURL(/\/search\?q=first$/);
  });
});

// #478: "Search this channel" links open the Search page limited to a channel.
for (const colorScheme of ["light", "dark"] as const) {
  test.describe(`search links, 360px, ${colorScheme}`, () => {
    test.use({ viewport: { width: 360, height: 800 }, colorScheme });

    test("Channels row and catalog header open /search?channel= without a search request", async ({
      page,
    }) => {
      const stub = await stubApi(page, { a: "Acme Labs", b: LONG_NAME });
      let searchRequests = 0;
      page.on("request", (r) => {
        if (new URL(r.url()).pathname === "/api/search") searchRequests++;
      });

      const expectTarget = async (link: ReturnType<Page["getByRole"]>) => {
        await expect(link).toBeVisible();
        await expect
          .poll(async () => {
            const box = await link.boundingBox();
            return box !== null && box.width >= 44 && box.height >= 44;
          })
          .toBe(true);
        const colours = await link.evaluate((el) => ({
          text: getComputedStyle(el).color,
          bg: getComputedStyle(document.body).backgroundColor,
        }));
        expect(colours.text).not.toBe(colours.bg);
      };
      const landed = async () => {
        await expect(page).toHaveURL(new RegExp(`/search\\?channel=${A}$`));
        await expect(chip(page)).toContainText("Channel: Acme Labs");
        await expect(
          page.getByText("Search what was said in processed videos"),
        ).toBeVisible();
      };

      await page.goto("/channels");
      const rowLink = page.getByRole("link", {
        name: "Search this channel: Acme Labs",
      });
      await expectTarget(rowLink);
      // The long-named second row wraps its actions inside the card.
      await expect(
        page.getByRole("link", { name: `Search this channel: ${LONG_NAME}` }),
      ).toBeVisible();
      await noHorizontalOverflow(page);
      await rowLink.click();
      await landed();

      await page.goto(`/channels/${A}/catalog`);
      const headerLink = page.getByRole("link", { name: "Search this channel" });
      await expectTarget(headerLink);
      await expectTarget(
        page.getByRole("link", { name: "Videos from this channel" }),
      );
      await noHorizontalOverflow(page);
      await headerLink.click();
      await landed();

      expect(searchRequests).toBe(0);
      expect(stub.seen).toEqual([]);
    });
  });
}
