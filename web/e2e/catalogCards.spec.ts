import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #466 item 5: the channel catalog and the playlist import are tables from 640 px
// up and one stacked card per row below, so the title link, Retry metadata and the
// Status are on screen without sideways scroll. Machine and font independent:
// geometry is compared with the viewport and the region, never with a fixed scroll
// bound, and every reading goes through expect.poll (no sleeps).
// Offline: /api/** is stubbed with page.route.

const UC = `UC${"a".repeat(22)}`;
const LONG_TITLE =
  "A remarkably long upload title that keeps going across several lines of a narrow phone screen";
const LONG_DESCRIPTION = "Lorem ipsum dolor sit amet. ".repeat(15).trim();
const vid = (n: number) => `v${String(n).padStart(10, "0")}`;

function upload(n: number, over: Record<string, unknown> = {}) {
  return {
    video_id: vid(n),
    title: `Upload ${n}`,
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

const UPLOADS = [
  upload(1, { title: LONG_TITLE, description: LONG_DESCRIPTION }),
  upload(2, { known: true, processing_status: "done" }),
  upload(3, {
    enrichment_state: "failed",
    description: null,
    published_at: null,
  }),
];

async function stubCatalog(page: Page, uploads = UPLOADS) {
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const catalog = {
      channel_id: UC,
      limit: 50,
      total_count: uploads.length,
      items: uploads,
    };
    const body = path.endsWith("/catalog")
      ? catalog
      : path.endsWith("/catalog/discover")
        ? catalog
        : path === `/api/channels/${UC}`
          ? {
              channel_id: UC,
              title: "Example channel",
              handle: null,
              active: true,
              added_at: "2026-09-01T00:00:00Z",
              monitor_from: "2026-09-01T00:00:00Z",
              video_count: 2,
            }
          : { items: [], total: 0, offset: 0, limit: 50 };
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

const PLAYLIST = "https://www.youtube.com/playlist?list=PLabcdefghijkl";
const ENTRIES = [
  { video_id: "Ab_-123xyZ0", title: LONG_TITLE, known: false, status: null },
  { video_id: "dQw4w9WgXcQ", title: "Two", known: true, status: "done" },
];

async function stubPlaylist(page: Page, entries = ENTRIES) {
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/playlists/resolve"
        ? {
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
          }
        : { items: [], total: 0, offset: 0, limit: 50 };
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

/** Every element of the locator has a box inside [0, width] (one polled reading). */
async function expectInsideViewport(l: Locator, width: number) {
  await expect
    .poll(() =>
      l.evaluateAll(
        (els, w) =>
          els.every((el) => {
            const b = el.getBoundingClientRect();
            return b.width > 0 && b.left >= 0 && b.right <= w;
          }),
        width,
      ),
    )
    .toBe(true);
}

/** Every element's hit area (box, or the label that wraps a checkbox) is at least 44 x 44. */
async function expectTapTargets(l: Locator) {
  await expect
    .poll(() =>
      l.evaluateAll((els) =>
        els.every((el) => {
          const target =
            el instanceof HTMLInputElement && el.labels?.[0]
              ? el.labels[0]
              : el;
          const b = target.getBoundingClientRect();
          return b.width >= 44 - 0.5 && b.height >= 44 - 0.5;
        }),
      ),
    )
    .toBe(true);
}

async function expectNoSidewaysScroll(page: Page, scope: Locator) {
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          document.documentElement.scrollWidth <=
          document.documentElement.clientWidth,
      ),
    )
    .toBe(true);
  await expect
    .poll(() =>
      scope.evaluate(
        (el) =>
          [el, ...Array.from(el.querySelectorAll("*"))].filter(
            (e) => e.scrollWidth > e.clientWidth,
          ).length,
      ),
    )
    .toBe(0);
}

async function openPlaylist(page: Page) {
  await page.goto(`/playlists/import?url=${encodeURIComponent(PLAYLIST)}`);
  await expect(page.getByRole("heading", { name: "My list" })).toBeVisible();
}

for (const scheme of ["light", "dark"] as const) {
  for (const width of [360, 320]) {
    test(`Channel catalog cards: every row control is on screen (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubCatalog(page);
      await page.goto(`/channels/${UC}/catalog`);
      const list = page.getByRole("region", { name: "Channel uploads" });
      await expect(list.getByRole("table")).toHaveCount(0);
      await expect(page.getByRole("columnheader")).toHaveCount(0);
      const cards = list.getByRole("listitem");
      await expect(cards).toHaveCount(3);
      expect(await list.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
        false,
      );

      const [first, known, failed] = [cards.nth(0), cards.nth(1), cards.nth(2)];
      const controls = [
        first.getByRole("checkbox", { name: `Select ${LONG_TITLE}` }),
        first.getByRole("link", { name: LONG_TITLE }),
        first.getByRole("button", { name: "Show more" }),
        first.getByText("New", { exact: true }),
        known.getByRole("checkbox", { name: "Select Upload 2" }),
        known.getByRole("link", { name: "Upload 2" }),
        known.getByText("Already known · Analysed"),
        failed.getByRole("link", { name: "Upload 3" }),
        failed.getByRole("button", { name: "Retry metadata for Upload 3" }),
        failed.getByText("Metadata unavailable"),
        failed.getByText("New", { exact: true }),
      ];
      for (const c of controls) {
        await expect(c).toHaveCount(1);
        await expectInsideViewport(c, width);
      }
      await expect(known.getByRole("checkbox")).toBeDisabled();
      await expect(first.locator("dt")).toHaveText([
        "Description",
        "Published",
        "Status",
      ]);
      await expectTapTargets(
        list
          .getByRole("checkbox")
          .or(list.getByRole("link"))
          .or(list.getByRole("button")),
      );
      await expectNoSidewaysScroll(page, list);
    });
  }

  test(`Playlist import cards: every row control is on screen (${scheme}, 360px)`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 900 });
    await stubPlaylist(page);
    await openPlaylist(page);
    const list = page.getByRole("region", { name: "Playlist videos" });
    await expect(list.getByRole("table")).toHaveCount(0);
    const cards = list.getByRole("listitem");
    await expect(cards).toHaveCount(2);
    expect(await list.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
      false,
    );
    for (const c of [
      cards.nth(0).getByRole("checkbox", { name: `Select ${LONG_TITLE}` }),
      cards.nth(0).getByRole("link", { name: LONG_TITLE }),
      cards.nth(0).getByText("New", { exact: true }),
      cards.nth(1).getByRole("link", { name: "Two" }),
    ]) {
      await expect(c).toHaveCount(1);
      await expectInsideViewport(c, 360);
    }
    await expect(cards.nth(0).locator("dt")).toHaveText(["Status"]);
    await expectTapTargets(
      list
        .getByRole("checkbox")
        .or(list.getByRole("link"))
        .or(list.getByRole("button")),
    );
    await expectNoSidewaysScroll(page, list);
  });
}

test("Channel catalog: a selected card says so in text and the selection survives widening", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await stubCatalog(page);
  await page.goto(`/channels/${UC}/catalog`);
  const list = page.getByRole("region", { name: "Channel uploads" });
  await page.getByRole("checkbox", { name: `Select ${LONG_TITLE}` }).check();
  await expect(list.getByText("New · Selected")).toBeVisible();
  await page.getByRole("button", { name: "Show more" }).click();
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(list.getByRole("table")).toHaveCount(1);
  await expect(list.getByRole("columnheader")).toHaveText([
    "Select",
    "Title",
    "Description",
    "Published",
    "Status",
  ]);
  expect(await list.getAttribute("tabindex")).toBe("0");
  await expect(
    page.getByRole("checkbox", { name: `Select ${LONG_TITLE}` }),
  ).toBeChecked();
  await expect(page.getByRole("button", { name: "Show less" })).toBeVisible();
});

test("Playlist import: at 1280 px the table is there with its headers and a labelled region", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubPlaylist(page);
  await openPlaylist(page);
  const list = page.getByRole("region", { name: "Playlist videos" });
  await expect(list.getByRole("table")).toHaveCount(1);
  await expect(list.getByRole("listitem")).toHaveCount(0);
  await expect(list.getByRole("columnheader")).toHaveText([
    "Select",
    "Title",
    "Status",
  ]);
  expect(await list.getAttribute("tabindex")).toBe("0");
});

test("Channel catalog: at 640 px the table's own minimum width is at most 38rem", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 900 });
  await stubCatalog(page);
  await page.goto(`/channels/${UC}/catalog`);
  const table = page
    .getByRole("region", { name: "Channel uploads" })
    .getByRole("table");
  await expect(table).toHaveCount(1);
  // The CSS rule, not a measured scroll: how much a wide font adds is not asserted.
  await expect
    .poll(() =>
      table.evaluate((el) => {
        const rem = parseFloat(
          getComputedStyle(document.documentElement).fontSize,
        );
        return parseFloat(getComputedStyle(el).minWidth) / rem;
      }),
    )
    .toBeLessThanOrEqual(38);
});

for (const width of [640, 768]) {
  test(`Channel catalog: no word of Published or Status is split at ${width} px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await stubCatalog(page);
    await page.goto(`/channels/${UC}/catalog`);
    const table = page
      .getByRole("region", { name: "Channel uploads" })
      .getByRole("table");
    await expect(table).toHaveCount(1);
    // A word is split when its own client rects span more than one line box.
    await expect
      .poll(() =>
        table.evaluate((t) => {
          const cells = Array.from(
            t.querySelectorAll("tbody td:nth-child(4), tbody td:last-child"),
          );
          const split: string[] = [];
          for (const cell of cells) {
            const walker = document.createTreeWalker(
              cell,
              NodeFilter.SHOW_TEXT,
            );
            for (let n = walker.nextNode(); n; n = walker.nextNode()) {
              const text = n.textContent ?? "";
              for (const m of text.matchAll(/\S+/g)) {
                const r = document.createRange();
                r.setStart(n, m.index);
                r.setEnd(n, m.index + m[0].length);
                const lines = new Set(
                  Array.from(r.getClientRects()).map((c) => Math.round(c.top)),
                );
                if (lines.size > 1) split.push(m[0]);
              }
            }
          }
          return split;
        }),
      )
      .toEqual([]);
  });
}

// #496: a title with no spaces wraps inside its cell, so the table never widens
// past its region. Readings are the region's own box against its content.
const UNBROKEN_TITLE = "Abcdefghij".repeat(6);

for (const scheme of ["light", "dark"] as const) {
  for (const width of [640, 768, 1024]) {
    test(`Channel catalog: an unbroken 60-character title does not scroll the table (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubCatalog(page, [upload(1, { title: UNBROKEN_TITLE })]);
      await page.goto(`/channels/${UC}/catalog`);
      const list = page.getByRole("region", { name: "Channel uploads" });
      await expect(list.getByRole("table")).toHaveCount(1);
      await expect(
        list.getByRole("link", { name: UNBROKEN_TITLE }),
      ).toBeVisible();
      await expectNoSidewaysScroll(page, list);
    });

    test(`Playlist import: an unbroken 60-character title does not scroll the table (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubPlaylist(page, [
        {
          video_id: "Ab_-123xyZ0",
          title: UNBROKEN_TITLE,
          known: false,
          status: null,
        },
      ]);
      await openPlaylist(page);
      const list = page.getByRole("region", { name: "Playlist videos" });
      await expect(list.getByRole("table")).toHaveCount(1);
      await expect(
        list.getByRole("link", { name: UNBROKEN_TITLE }),
      ).toBeVisible();
      await expectNoSidewaysScroll(page, list);
    });
  }
}
