import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #466 item 2: the Ops queue depth is a table from 640 px up and one stacked
// card per kind below, so the `dead` count is on screen without sideways scroll.
// Machine and font independent: geometry is compared with the viewport and with
// the region, never with a fixed scroll bound, and read through expect.poll.
// Offline: /api/** is stubbed with page.route.

const QUEUE = {
  ingest: { pending: 0, running: 1, done: 123456, dead: 5678 },
  transcribe: { pending: 12, running: 3, done: 9, dead: 1 },
  analyze: { pending: 0, running: 0, done: 4, dead: 0 },
};
const STATES = ["pending", "running", "done", "dead"];

async function stubOps(page: Page, queue: Record<string, unknown> = QUEUE) {
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body =
      path === "/api/ops/jobs"
        ? { items: [], next_before_id: null }
        : path === "/api/ops/channels"
          ? { items: [] }
          : path === "/api/healthz"
            ? { status: "ok", queue }
            : null;
    return route.fulfill({
      status: body === null ? 404 : 200,
      contentType: "application/json",
      body: JSON.stringify(body ?? { detail: "x" }),
    });
  });
}

const depthRegion = (page: Page) =>
  page.getByRole("region", { name: "Queue depth by kind" });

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

async function expectNoSidewaysScroll(page: Page, region: Locator) {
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
      region.evaluate(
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
    test(`Ops queue depth cards: every dead count is on screen (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page);
      await page.goto("/ops");
      const region = depthRegion(page);
      await expect(region.getByRole("table")).toHaveCount(0);
      await expect(region.getByRole("columnheader")).toHaveCount(0);
      const cards = region.getByRole("listitem");
      await expect(cards).toHaveCount(3);

      // Every (kind, state) count, once, labelled by its state, 0 included.
      for (const [kind, counts] of Object.entries(QUEUE)) {
        const card = cards.filter({ hasText: new RegExp(`^${kind}`) });
        await expect(card).toHaveCount(1);
        await expect(card.locator("dt")).toHaveText(STATES);
        await expect(card.locator("dd")).toHaveText(
          STATES.map((s) => String(counts[s as keyof typeof counts])),
        );
      }
      await expect(page.getByText("5679 dead jobs")).toBeVisible();

      // The dead count of every kind: inside the viewport and inside the region.
      const dead = region.locator("dt", { hasText: /^dead$/ });
      await expect(dead).toHaveCount(3);
      const deadValues = region.locator(".ops__fact:last-child dd");
      await expect(deadValues).toHaveCount(3);
      await expectInsideViewport(dead.or(deadValues), width);
      await expectNoSidewaysScroll(page, region);
      expect(await region.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
        false,
      );
      // The big counts fit too.
      await expectInsideViewport(region.locator("dd"), width);
    });
  }
}

test("Ops queue depth: from 640 px up the table keeps its headers and counts", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 900 });
  await stubOps(page);
  await page.goto("/ops");
  const region = depthRegion(page);
  await expect(region.getByRole("listitem")).toHaveCount(0);
  await expect(region.getByRole("columnheader")).toHaveText([
    "Kind",
    ...STATES,
  ]);
  await expect(region.getByRole("row")).toHaveCount(4);
  await expect(
    region.getByRole("row", { name: /^ingest/ }).getByRole("cell"),
  ).toHaveText(["0", "1", "123456", "5678"]);
  expect(await region.getAttribute("tabindex")).toBe("0");

  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(region.getByRole("table")).toHaveCount(1);
});

test("Ops queue depth: the layout follows the width without a reload", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubOps(page);
  await page.goto("/ops");
  const region = depthRegion(page);
  await expect(region.getByRole("table")).toHaveCount(1);
  await page.setViewportSize({ width: 639, height: 900 });
  await expect(region.getByRole("table")).toHaveCount(0);
  await expect(region.getByRole("listitem")).toHaveCount(3);
  await page.setViewportSize({ width: 640, height: 900 });
  await expect(region.getByRole("table")).toHaveCount(1);
});
