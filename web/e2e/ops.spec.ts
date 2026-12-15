import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #461: on the Ops jobs table, short verb buttons keep one line and Actions
// comes before Last error. #462: below 1152 px each job is a stacked card, so
// Retry and Cancel processing are on screen without sideways scroll. #465: the
// breakpoint is 1152 px (the page column width) and, with the worst-case fixture,
// Actions is inside the jobs region at every width from 360 px up.
// Offline: /api/** is stubbed with page.route.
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

async function stubOps(
  page: Page,
  items: Record<string, unknown>[] = [
    job(1, { last_error: LONG_ERROR }),
    job(2, { state: "pending", error_class: null, finished_at: null }),
  ],
) {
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
  await expect
    .poll(() =>
      l.evaluate((el) => {
        const b = el.getBoundingClientRect();
        const range = document.createRange();
        range.selectNodeContents(el);
        return {
          tall: b.height <= 44.5,
          wide: b.width >= 44,
          lines: range.getClientRects().length,
        };
      }),
    )
    .toEqual({ tall: true, wide: true, lines: 1 });
}

/** The page has no sideways scroll; polled, so a layout that settles late is waited for. */
async function expectNoPageScroll(page: Page) {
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

const HEADERS = [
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
];

const jobsRegion = (page: Page) =>
  page.getByRole("region", { name: "Jobs list" });

/** Every button and link in the locator is at least 44 x 44 px (one polled reading). */
async function expectTapTargets(scope: Locator) {
  await expect
    .poll(() =>
      scope.evaluate((el) =>
        Array.from(el.querySelectorAll("button, a"))
          .map((e) => e.getBoundingClientRect())
          .filter((r) => r.width < 44 || r.height < 44)
          .map((r) => `${r.width}x${r.height}`),
      ),
    )
    .toEqual([]);
}

/** The worst case for the Actions column: long title and error class, progress, an overdue cancel, an estimate. */
const WORST_CASE = [
  job(1, {
    video_title:
      "A very long video title that goes on and on to push the Video column wide",
    error_class: "LLM_INVALID_OUTPUT",
    last_error: LONG_ERROR,
  }),
  job(2, {
    state: "running",
    error_class: null,
    finished_at: null,
    locked_by: "w1",
    heartbeat_at: "2026-10-01T12:00:00Z",
    progress: {
      percent: 40,
      done_sec: 400,
      duration_sec: 1000,
      elapsed_sec: 300,
      eta_sec: 720,
      estimated_sec: 600,
      estimate_source: "default",
      updated_at: new Date().toISOString(),
    },
  }),
  job(3, {
    state: "running",
    kind: "analyze",
    error_class: null,
    finished_at: null,
    locked_by: "w1",
    heartbeat_at: "2026-10-01T12:00:00Z",
    cancel_requested_at: "2026-10-01T12:00:00Z",
    cancel_overdue: true,
  }),
  job(4, {
    state: "pending",
    error_class: null,
    finished_at: null,
    progress: {
      percent: null,
      done_sec: null,
      duration_sec: 1000,
      elapsed_sec: null,
      eta_sec: 600,
      estimated_sec: 600,
      estimate_source: "history",
      updated_at: null,
    },
  }),
];

/** Retry (dead job) and Cancel processing (running job) lie inside the region's box, `margin` px from its right edge. One polled reading. */
async function expectActionsInside(
  page: Page,
  names: string[],
  margin: number,
) {
  const region = jobsRegion(page);
  for (const name of names) {
    const btn = region.getByRole("button", { name, exact: true }).first();
    await expect
      .poll(async () => {
        const r = await box(region);
        const b = await box(btn);
        return {
          left: b.x >= r.x,
          right: b.x + b.width <= r.x + r.width - margin,
        };
      })
      .toEqual({ left: true, right: true });
  }
}

/** In table mode no word, number or date in Video, Error class and Time wraps inside itself: every whitespace-separated token is one line. Polled. */
async function expectNoTokenBreaks(page: Page) {
  await expect
    .poll(() =>
      jobsRegion(page)
        .getByRole("table")
        .evaluate((table) => {
          const bad: string[] = [];
          for (const row of Array.from(table.querySelectorAll("tbody tr"))) {
            for (const col of [1, 6, 7]) {
              const cell = row.children[col] as Element;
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
                  if (r.getClientRects().length !== 1) bad.push(m[0]);
                }
              }
            }
          }
          return bad;
        }),
    )
    .toEqual([]);
}

for (const scheme of ["light", "dark"] as const) {
  for (const width of [360, 640, 768, 1024, 1151, 1152, 1280]) {
    const table = width >= 1152;
    test(`Ops jobs: Actions inside the region without scrolling (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page, WORST_CASE);
      await page.goto("/ops");
      const region = jobsRegion(page);
      if (table) {
        await expect(region.getByRole("table")).toHaveCount(1);
        await expect(region.getByRole("listitem")).toHaveCount(0);
      } else {
        await expect(region.getByRole("listitem")).toHaveCount(4);
        await expect(region.getByRole("table")).toHaveCount(0);
      }
      await expect.poll(() => region.evaluate((el) => el.scrollLeft)).toBe(0);
      const margin = table ? 16 : 0;
      await expectActionsInside(page, ["Retry", "Cancel processing"], margin);
      await expectNoPageScroll(page);
      if (table) await expectNoTokenBreaks(page);

      await region.getByRole("button", { name: "Retry", exact: true }).click();
      await expect(
        region.getByRole("button", { name: "Confirm retry" }),
      ).toBeFocused();
      await expectActionsInside(page, ["Confirm retry", "Cancel"], margin);
      await expectNoPageScroll(page);

      if (width === 1280) {
        // Without the expanded error only Last error (right of Actions) may overflow, by less than its floor.
        await expect
          .poll(() => region.evaluate((el) => el.scrollWidth - el.clientWidth))
          .toBeLessThan(96);
      }
    });
  }
}

for (const scheme of ["light", "dark"] as const) {
  for (const width of [1280, 1152]) {
    test(`Ops jobs table: one-line buttons, Actions before Last error (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubOps(page);
      await page.goto("/ops");
      const region = jobsRegion(page);
      const table = region.getByRole("table");
      await expect(table.getByRole("row")).toHaveCount(3);
      await expect(region.getByRole("listitem")).toHaveCount(0);

      await expect(table.getByRole("columnheader")).toHaveText(HEADERS);
      // Actions is left of Last error (one polled reading).
      await expect
        .poll(async () => {
          const actions = await box(
            table.getByRole("columnheader", { name: "Actions" }),
          );
          const error = await box(
            table.getByRole("columnheader", { name: "Last error" }),
          );
          return actions.x < error.x;
        })
        .toBe(true);

      const retry = table.getByRole("button", { name: "Retry", exact: true });
      await expectOneLine(retry);
      await expectOneLine(
        table.getByRole("button", { name: "Cancel processing" }),
      );
      await expectTapTargets(table);

      await retry.click();
      const confirm = table.getByRole("button", { name: "Confirm retry" });
      await expect(confirm).toBeFocused();
      await expectOneLine(confirm);
      await expectOneLine(
        table.getByRole("button", { name: "Cancel", exact: true }),
      );
      await expectNoPageScroll(page);
    });
  }
}

for (const scheme of ["light", "dark"] as const) {
  test(`Ops jobs cards: Retry is on screen with the state, no sideways scroll (${scheme}, 360px)`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 900 });
    await stubOps(page);
    await page.goto("/ops");
    const region = jobsRegion(page);
    await expect(region.getByRole("listitem")).toHaveCount(2);
    await expect(region.getByRole("table")).toHaveCount(0);

    const card = region.getByRole("listitem").nth(0);
    const retry = card.getByRole("button", { name: "Retry", exact: true });
    await retry.scrollIntoViewIfNeeded();
    await expect(retry).toBeVisible();

    // Polled as one reading: the layout may still be settling when the card appears.
    await expect
      .poll(async () => {
        const r = await box(retry);
        const stateDd = await box(card.locator(".ops__fact dd").nth(0));
        const kindDt = await box(card.locator("dt", { hasText: /^Kind$/ }));
        return {
          inside: r.x >= 0 && r.x + r.width <= 360 && r.y + r.height <= 900,
          belowState: r.y >= stateDd.y + stateDd.height - 0.5,
          aboveKind: r.y + r.height <= kindDt.y + 0.5,
        };
      })
      .toEqual({ inside: true, belowState: true, aboveKind: true });

    // Nothing scrolls: not the page, not the region, not any element in it.
    await expectNoPageScroll(page);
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
    expect(await region.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
      false,
    );
  });

  test(`Ops jobs cards: item order (${scheme}, 360px)`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 900 });
    await stubOps(page);
    await page.goto("/ops");
    const cards = jobsRegion(page).getByRole("listitem");
    await expect(cards).toHaveCount(2);
    const expected = [
      [
        "State",
        "Actions",
        "Kind",
        "Attempts",
        "Error class",
        "Time",
        "Last error",
      ],
      ["State", "Actions", "Kind", "Attempts", "Error class", "Time"],
    ];
    for (const [i, labels] of expected.entries()) {
      const dts = cards.nth(i).locator("dt");
      await expect(dts).toHaveText(labels);
      // Each label's box is below the previous one (one polled reading).
      await expect
        .poll(() =>
          dts.evaluateAll((els) =>
            els.every(
              (e, k) =>
                k === 0 ||
                e.getBoundingClientRect().y >
                  (els[k - 1] as Element).getBoundingClientRect().y,
            ),
          ),
        )
        .toBe(true);
    }
    await expect(cards.nth(0)).toContainText("Job #1");
    await expect(
      cards.nth(0).getByRole("link", { name: "Video number 1" }),
    ).toHaveAttribute("href", "/videos/aaaaaaaaa11");
  });

  test(`Ops jobs cards: tap targets, one-line labels, no page scroll (${scheme}, 360px)`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 360, height: 900 });
    // Job 1 has the six-sentence error; job 3 an unbroken 200-character token.
    await stubOps(page, [
      job(1, { last_error: LONG_ERROR }),
      job(2, { state: "pending", error_class: null, finished_at: null }),
      job(3, { last_error: "x".repeat(200) }),
    ]);
    await page.goto("/ops");
    const cards = jobsRegion(page).getByRole("listitem");
    await expect(cards).toHaveCount(3);
    await expectTapTargets(jobsRegion(page));
    await expectOneLine(
      cards.nth(0).getByRole("button", { name: "Retry", exact: true }),
    );
    await expectOneLine(
      cards.nth(1).getByRole("button", { name: "Cancel processing" }),
    );
    await expectNoPageScroll(page);

    await cards
      .nth(0)
      .getByRole("button", { name: "Retry", exact: true })
      .click();
    const confirm = cards.nth(0).getByRole("button", { name: "Confirm retry" });
    await expect(confirm).toBeFocused();
    await expectOneLine(confirm);
    await expectOneLine(
      cards.nth(0).getByRole("button", { name: "Cancel", exact: true }),
    );
    await expectTapTargets(cards.nth(0));
    await expectNoPageScroll(page);

    await cards.nth(0).getByRole("button", { name: "Show full error" }).click();
    await expect(cards.nth(0).locator("pre")).toBeVisible();
    await expectNoPageScroll(page);

    await cards.nth(2).getByRole("button", { name: "Show full error" }).click();
    await expect(cards.nth(2).locator("pre")).toHaveText("x".repeat(200));
    await expectNoPageScroll(page);
    const pre = await box(cards.nth(2).locator("pre"));
    expect(pre.x + pre.width).toBeLessThanOrEqual(360);
    await expectTapTargets(jobsRegion(page));
  });
}

test("Ops jobs: crossing 1152 px keeps an open Retry confirmation", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubOps(page);
  await page.goto("/ops");
  const region = jobsRegion(page);
  await region.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(
    region.getByRole("button", { name: "Confirm retry" }),
  ).toBeFocused();

  for (const width of [1151, 360]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(region.getByRole("table")).toHaveCount(0);
    await expect(region.getByRole("listitem")).toHaveCount(2);
    await expect(
      region
        .getByRole("listitem")
        .nth(0)
        .getByRole("button", { name: "Confirm retry" }),
    ).toBeFocused();
  }

  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(region.getByRole("table")).toHaveCount(1);
  await expect(
    region.getByRole("table").getByRole("button", { name: "Confirm retry" }),
  ).toBeFocused();
});
