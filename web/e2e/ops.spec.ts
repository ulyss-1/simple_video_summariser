import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #461: on the Ops jobs table, short verb buttons keep one line and Actions
// comes before Last error. Offline: /api/** is stubbed with page.route.
const LONG_ERROR = Array.from(
  { length: 6 },
  (_, i) =>
    `Sentence ${i + 1} of a long failure message that keeps going and going well past any cell width.`,
).join(" ");

function job(id: number, over: Record<string, unknown>) {
  return {
    id,
    video_id: `aaaaaaaaa${id}${id}`,
    video_title: `Video number ${id}`,
    kind: "transcribe",
    dedupe_key: "k",
    state: "dead",
    priority: 0,
    attempts: 3,
    error_class: "TOOL_FAILURE",
    last_error: null,
    run_after: "2026-10-01T12:00:00Z",
    locked_by: null,
    cancel_overdue: false,
    cancel_requested_at: null,
    heartbeat_at: null,
    finished_at: "2026-10-01T12:00:00Z",
    created_at: "2026-09-30T08:05:00Z",
    progress: null,
    ...over,
  };
}

async function stubOps(page: Page) {
  const items = [
    job(1, { last_error: LONG_ERROR }),
    job(2, { state: "pending", error_class: null, finished_at: null }),
  ];
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/ops/jobs"
        ? { items, next_before_id: null }
        : path === "/api/ops/channels"
          ? { items: [] }
          : path === "/api/healthz"
            ? { status: "ok", queue: {} }
            : null;
    if (body === null)
      return route.fulfill({
        status: 404,
        contentType: "application/json",
        body: '{"detail":"x"}',
      });
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

async function box(l: Locator) {
  const b = await l.boundingBox();
  if (b === null) throw new Error("no bounding box");
  return b;
}

/** One line of text: the label's Range has a single client rect and the button is one line tall. */
async function expectOneLine(l: Locator) {
  await expect(l).toBeVisible();
  const b = await box(l);
  expect(b.height).toBeLessThanOrEqual(44.5);
  expect(b.width).toBeGreaterThanOrEqual(44);
  const rects = await l.evaluate((el) => {
    const range = document.createRange();
    range.selectNodeContents(el);
    return range.getClientRects().length;
  });
  expect(rects).toBe(1);
}

const noPageScroll = (page: Page) =>
  page.evaluate(
    () =>
      document.documentElement.scrollWidth <=
      document.documentElement.clientWidth,
  );

for (const scheme of ["light", "dark"] as const) {
  for (const width of [1280, 360]) {
    test(`Ops jobs: one-line buttons, Actions before Last error (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page);
      await page.goto("/ops");
      const table = page
        .getByRole("region", { name: "Jobs list" })
        .getByRole("table");
      await expect(table.getByRole("row")).toHaveCount(3);

      const headers = table.getByRole("columnheader");
      await expect(headers).toHaveText([
        "Job",
        "Video",
        "Kind",
        "State",
        "Progress",
        "Attempts",
        "Error class",
        "Time",
        "Actions",
        "Last error",
      ]);
      const actionsX = (
        await box(table.getByRole("columnheader", { name: "Actions" }))
      ).x;
      const errorX = (
        await box(table.getByRole("columnheader", { name: "Last error" }))
      ).x;
      expect(actionsX).toBeLessThan(errorX);

      const retry = table.getByRole("button", { name: "Retry", exact: true });
      await expectOneLine(retry);
      await expectOneLine(
        table.getByRole("button", { name: "Cancel processing" }),
      );

      // Every button in the table keeps the 44 px tap size.
      for (const b of await table.getByRole("button").all()) {
        const bb = await box(b);
        expect(bb.width).toBeGreaterThanOrEqual(44);
        expect(bb.height).toBeGreaterThanOrEqual(44);
      }

      await retry.click();
      const confirm = table.getByRole("button", { name: "Confirm retry" });
      await expect(confirm).toBeFocused();
      await expectOneLine(confirm);
      await expectOneLine(
        table.getByRole("button", { name: "Cancel", exact: true }),
      );
      expect(await noPageScroll(page)).toBe(true);
    });
  }
}

for (const scheme of ["light", "dark"] as const) {
  for (const width of [640, 360]) {
    test(`Ops jobs: no page-level horizontal scroll with a confirmation open (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page);
      await page.goto("/ops");
      const region = page.getByRole("region", { name: "Jobs list" });
      await region.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(
        region.getByRole("button", { name: "Confirm retry" }),
      ).toBeFocused();
      expect(await noPageScroll(page)).toBe(true);
      // The table scrolls inside its own region.
      const scrolls = await region.evaluate(
        (el) => el.scrollWidth > el.clientWidth,
      );
      expect(scrolls).toBe(true);
    });
  }
}
