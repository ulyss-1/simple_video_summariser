import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #466 item 6: Ops "Channels needing attention" is a table from 640 px up and one
// stacked card per channel below, so no word of the channel title, Conditions or
// Guidance is broken inside a word and the POST line is on screen.
// Machine and font independent: geometry is compared with the viewport and the
// region, never with a fixed scroll bound, and read through expect.poll.
// Offline: /api/** is stubbed with page.route.

const BOTH = {
  channel_id: "UCbothbothbothbothbothbo",
  title: "Cooking with Anna and her very patient friends",
  poll_failing_since: "2026-10-02T00:00:00Z",
  poll_failures: 3,
  last_poll_err: "failed",
  feed_gap_detected_at: "2026-10-01T00:00:00Z",
  feed_gap_reason: "no_anchor",
};
const GAP_ONLY = {
  ...BOTH,
  channel_id: "UCgaponlygaponlygaponly",
  title: "Gap only channel",
  poll_failing_since: null,
  poll_failures: 0,
  last_poll_err: null,
};
const FAIL_ONLY = {
  ...BOTH,
  channel_id: "UCfailonlyfailonlyfailon",
  title: "Failure only channel",
  feed_gap_detected_at: null,
  feed_gap_reason: null,
};
const NO_TITLE = {
  ...GAP_ONLY,
  channel_id: "UCnotitlenotitlenotitle",
  title: null,
};
const ITEMS = [BOTH, GAP_ONLY, FAIL_ONLY, NO_TITLE];

async function stubOps(page: Page, items: Record<string, unknown>[] = ITEMS) {
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/ops/jobs"
        ? { items: [], next_before_id: null }
        : path === "/api/ops/channels"
          ? { items }
          : path === "/api/healthz"
            ? { status: "ok", queue: {} }
            : null;
    return route.fulfill({
      status: body === null ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: "x" }),
    });
  });
}

const region = (page: Page) =>
  page.getByRole("region", { name: "Channels needing attention table" });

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
    test(`Ops channels needing attention cards: legible, POST line on screen (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page);
      await page.goto("/ops");
      const reg = region(page);
      await expect(reg.getByRole("table")).toHaveCount(0);
      await expect(reg.getByRole("columnheader")).toHaveCount(0);
      const cards = reg.getByRole("listitem");
      await expect(cards).toHaveCount(4);

      const both = cards.nth(0);
      await expect(both.locator("dt")).toHaveText([
        "Conditions",
        "Detected",
        "Guidance",
      ]);
      await expect(both.getByText("RSS polling failure (3)")).toBeVisible();
      await expect(
        both.getByText("Feed gap could not be recovered: no safe anchor"),
      ).toBeVisible();
      await expect(cards.nth(2).locator("dt")).toHaveText([
        "Conditions",
        "Detected",
      ]);
      await expect(cards.nth(3)).toContainText("UCnotitlenotitlenotitle");

      // The POST line (the only text allowed to break anywhere) is fully on screen
      // and inside the region.
      const code = reg.locator("code");
      await expect(code).toHaveCount(3);
      await expect
        .poll(() =>
          code.evaluateAll((els, w) => {
            const r = (els[0] as Element)
              .closest('[role="region"]')!
              .getBoundingClientRect();
            return els.every((el) => {
              const b = el.getBoundingClientRect();
              return (
                b.width > 0 &&
                b.left >= 0 &&
                b.right <= w &&
                b.left >= r.left &&
                b.right <= r.right
              );
            });
          }, width),
        )
        .toBe(true);

      // No word of the heading, Conditions, Detected or Guidance copy is split
      // across lines (the code line and the title-less channel ID are exempt).
      await expect
        .poll(() =>
          reg.evaluate((el) => {
            const bad: string[] = [];
            const items = Array.from(el.querySelectorAll("li")).slice(0, 3);
            for (const li of items) {
              const walker = document.createTreeWalker(
                li,
                NodeFilter.SHOW_TEXT,
              );
              for (let n = walker.nextNode(); n; n = walker.nextNode()) {
                if ((n.parentElement as Element).closest("code")) continue;
                for (const m of (n.textContent ?? "").matchAll(/\S+/g)) {
                  const r = document.createRange();
                  r.setStart(n, m.index);
                  r.setEnd(n, m.index + m[0].length);
                  if (r.getClientRects().length !== 1) bad.push(m[0]);
                }
              }
            }
            return bad;
          }),
        )
        .toEqual([]);

      await expectNoSidewaysScroll(page, reg);
      expect(await reg.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
        false,
      );
    });
  }
}

test("Ops channels needing attention: from 640 px up the table keeps its headers", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 900 });
  await stubOps(page);
  await page.goto("/ops");
  const reg = region(page);
  await expect(reg.getByRole("listitem")).toHaveCount(0);
  await expect(reg.getByRole("columnheader")).toHaveText([
    "Channel",
    "Conditions",
    "Detected",
    "Guidance",
  ]);
  await expect(reg.getByRole("row")).toHaveCount(5);
  expect(await reg.getAttribute("tabindex")).toBe("0");
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(reg.getByRole("table")).toHaveCount(1);
});

test("Ops channels needing attention: the layout follows the width without a reload", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubOps(page);
  await page.goto("/ops");
  const reg = region(page);
  await expect(reg.getByRole("table")).toHaveCount(1);
  await page.setViewportSize({ width: 639, height: 900 });
  await expect(reg.getByRole("table")).toHaveCount(0);
  await expect(reg.getByRole("listitem")).toHaveCount(4);
  await page.setViewportSize({ width: 640, height: 900 });
  await expect(reg.getByRole("table")).toHaveCount(1);
});

test("Ops channels needing attention: the empty list still reads No channels need attention", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await stubOps(page, []);
  await page.goto("/ops");
  await expect(page.getByText("No channels need attention")).toBeVisible();
  await expect(region(page)).toHaveCount(0);
});
