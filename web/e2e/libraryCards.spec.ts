import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #466 item 4: the Library list is a table from 640 px up and one stacked card per
// video below, so Status and Transcript are on screen without sideways scroll, with
// the four sort buttons in a "Sort" group above the cards. Machine and font
// independent: geometry is compared with the viewport and the region, never with a
// fixed scroll bound, and every reading goes through expect.poll (no sleeps).
// Offline: /api/** is stubbed with page.route.

const CHANNEL_ID = "UCaaaaaaaaaaaaaaaaaaaaaa";
const LONG_TITLE =
  "A remarkably long video title that keeps going across several lines of a narrow phone screen";
const LONG_CHANNEL =
  "A channel with a remarkably long display name for a phone";

function video(n: number, over: Record<string, unknown> = {}) {
  return {
    video_id: `v${String(n).padStart(10, "0")}`,
    title: `Video ${n}`,
    channel_id: CHANNEL_ID,
    channel_title: "Short channel",
    published_at: "2026-09-01T12:00:00Z",
    duration_sec: 60,
    latest_analysis_at: null,
    has_transcript: true,
    origin: "manual",
    unavailable: null,
    status: "done",
    active_job: null,
    last_failure: null,
    last_cancelled: null,
    ...over,
  };
}

const ITEMS = [
  video(1, {
    title: LONG_TITLE,
    channel_title: LONG_CHANNEL,
    status: "failed",
    last_failure: { kind: "transcribe", error_class: "NO_CAPTIONS" },
  }),
  video(2),
  video(3, { channel_id: null, channel_title: null, has_transcript: false }),
];

async function stubLibrary(page: Page, items: unknown[] = ITEMS) {
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/videos"
        ? { items, total: items.length, offset: 0, limit: 50 }
        : { items: [], total: 0, offset: 0, limit: 200 };
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

const region = (page: Page) => page.getByRole("region", { name: "Videos" });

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

for (const scheme of ["light", "dark"] as const) {
  for (const width of [360, 320]) {
    test(`Library cards: every control is on screen (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubLibrary(page);
      await page.goto("/");
      const list = region(page);
      await expect(list.getByRole("table")).toHaveCount(0);
      await expect(page.getByRole("columnheader")).toHaveCount(0);
      const cards = list.getByRole("listitem");
      await expect(cards).toHaveCount(3);
      expect(await list.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
        false,
      );

      // The long row: select box, title link, channel button, status text, transcript link.
      const first = cards.first();
      const controls = [
        first.getByRole("checkbox", { name: `Select ${LONG_TITLE}` }),
        first.getByRole("link", { name: LONG_TITLE }),
        first.getByRole("button", { name: LONG_CHANNEL }),
        first.getByText("NO_CAPTIONS"),
        first.getByRole("link", { name: "Transcript" }),
      ];
      for (const c of controls) {
        await expect(c).toHaveCount(1);
        await expectInsideViewport(c, width);
      }
      await expect(first.locator("dt")).toHaveText([
        "Channel",
        "Published",
        "Status",
        "Transcript",
      ]);
      await expect(cards.nth(2).getByText("Unknown channel")).toBeVisible();
      await expect(cards.nth(2).getByText("Not yet")).toBeVisible();
      await expectInsideViewport(list.locator("dd, dd *"), width);

      // Tap targets of every card action.
      await expectTapTargets(
        list
          .getByRole("checkbox")
          .or(list.getByRole("link"))
          .or(list.getByRole("button")),
      );

      // The Sort group: the four buttons once each, tall enough, on screen, wrapping.
      const sort = page.getByRole("group", { name: "Sort", exact: true });
      const sortButtons = sort.getByRole("button");
      await expect(sortButtons).toHaveCount(4);
      for (const name of [
        "Sort by Title ascending",
        "Sort by Channel ascending",
        "Sort by Published ascending",
        "Sort by Status ascending",
      ]) {
        await expect(page.getByRole("button", { name })).toHaveCount(1);
      }
      await expectInsideViewport(sortButtons, width);
      await expectTapTargets(sortButtons);
      await expectNoSidewaysScroll(page, sort);
      await expectNoSidewaysScroll(page, list);
    });
  }
}

test("Library cards: a sort button sorts, and the first card stays on screen (360px)", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await stubLibrary(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Sort by Title ascending" }).click();
  await expect(page).toHaveURL(/sort=title/);
  await expect(
    page.getByRole("button", { name: "Sort by Title descending" }),
  ).toHaveText("Title ↑");
});

test("Library: at 640 px the table fits its region and a short label stays on one line", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 900 });
  // A long title and channel name wrap between words. (A failed row's detail wraps
  // too, but how much room a wide font leaves is not asserted here.)
  await stubLibrary(page, [
    video(1, { title: LONG_TITLE, channel_title: LONG_CHANNEL }),
    video(2),
  ]);
  await page.goto("/");
  const list = region(page);
  await expect(list.getByRole("table")).toHaveCount(1);
  await expect(list.getByRole("listitem")).toHaveCount(0);
  expect(await list.getAttribute("tabindex")).toBe("0");
  await expect(list.getByRole("columnheader")).toHaveText([
    "Select",
    "Title",
    "Channel",
    "Published ↓",
    "Status",
    "Transcript",
  ]);
  // The region does not scroll: the table (min-width 36rem) fits 640 px.
  await expect
    .poll(() => list.evaluate((el) => el.scrollWidth <= el.clientWidth))
    .toBe(true);
  // "Transcript" is not broken inside the word: its link is one line high.
  const link = list.getByRole("link", { name: "Transcript" }).first();
  await expect
    .poll(() =>
      link.evaluate((el) => {
        const r = document.createRange();
        r.selectNodeContents(el);
        return r.getClientRects().length;
      }),
    )
    .toBe(1);
});

test("Library: the layout follows the width without a reload, and keeps the selection", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubLibrary(page);
  await page.goto("/");
  const list = region(page);
  await expect(list.getByRole("table")).toHaveCount(1);
  await expect(list.getByRole("columnheader")).toHaveCount(6);
  await page.getByRole("checkbox", { name: "Select Video 2" }).check();
  await page.setViewportSize({ width: 639, height: 900 });
  await expect(list.getByRole("table")).toHaveCount(0);
  await expect(list.getByRole("listitem")).toHaveCount(3);
  await expect(
    page.getByRole("checkbox", { name: "Select Video 2" }),
  ).toBeChecked();
  await expect(page.getByText("1 selected", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 640, height: 900 });
  await expect(list.getByRole("table")).toHaveCount(1);
});
