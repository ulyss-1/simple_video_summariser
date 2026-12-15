import type { Locator, Page } from "@playwright/test";
import { stubEmbed, VIDEO_ID } from "./fixtures/embedStub.ts";
import { expect, test } from "./fixtures/offline.ts";

// #466 item 3: Compare is stacked blocks (A over B under their run labels) below
// 640 px and the tables from there up, so run B is on screen without sideways scroll.
// Machine and font independent: geometry is compared with the viewport and with the
// region, never with a fixed scroll bound, and read through expect.poll.
// Offline: /api/** and the embed are stubbed.

const UNBROKEN = "U".repeat(70);
const LONG =
  "a long claim that goes on and on about nothing in particular ".repeat(4);

function run(id: number, model: string, claims: unknown[], quotes: unknown[]) {
  return {
    id,
    transcript_id: 1,
    transcript_source: "captions",
    chunk_strategy: "fixed",
    model,
    prompt_version: "v1",
    created_at: `2026-10-0${id}T08:09:10Z`,
    input_tokens: 1000 * id,
    output_tokens: 200,
    cache_read_tokens: null,
    cache_write_tokens: null,
    calls: null,
    cost_usd: null,
    duration_ms: null,
    tldr: `Summary of run ${id}`,
    speaker_roster: null,
    topics: [
      { seq: 0, title: `Topic of run ${id}`, summary: LONG, start_sec: 20 },
    ],
    claims,
    quotes,
  };
}
const claim = (text: string, start_sec: number) => ({
  text,
  speaker: "Ada",
  confidence: "high",
  start_sec,
  source_chunk_seq: 0,
});
const quote = (text: string, start_sec: number) => ({
  text,
  speaker: "Ada",
  start_sec,
  source_chunk_seq: 0,
});

// Run 2 is A (the newest), run 1 is B: the default selection.
const RUNS = [
  run(
    2,
    "model-alpha",
    [claim(`ALPHA ${LONG}`, 75), claim(`ALPHA ${UNBROKEN}`, 400)],
    [quote("ALPHA quote", 80)],
  ),
  run(
    1,
    "model-beta",
    [claim(`BETA ${LONG}`, 90), claim("BETA late", 700)],
    [quote("BETA quote", 85)],
  ),
];

async function stubCompare(page: Page) {
  await stubEmbed(page, "ready");
  await page.route("**/api/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = path.endsWith("/analyses")
      ? { items: RUNS, limit: 50, offset: 0, total: RUNS.length }
      : {
          video_id: VIDEO_ID,
          title: "My Video",
          channel_id: null,
          channel_title: null,
          published_at: null,
          duration_sec: 3723,
          latest_analysis_at: null,
          origin: "manual",
          unavailable: null,
          status: "done",
          active_job: null,
          last_failure: null,
          transcript: null,
          analysis: null,
        };
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
}

const REGIONS = [
  "Run details table",
  "TL;DR comparison",
  "Speakers comparison",
  "Topics comparison",
  "Claims comparison",
  "Quotes comparison",
];
const A = "Analysis A (model-alpha · v1)";
const B = "Analysis B (model-beta · v1)";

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

async function expectNoSidewaysScroll(page: Page, regions: Locator) {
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
      regions.evaluateAll(
        (rs) =>
          rs.flatMap((r) =>
            [r, ...Array.from(r.querySelectorAll("*"))]
              // The seek button's 44 px hit area (::after) sticks out of a narrower
              // button without scrolling anything; it is checked on its own below.
              .filter(
                (e) =>
                  e.scrollWidth > e.clientWidth &&
                  !e.classList.contains("timestamp"),
              )
              .map(
                (e) =>
                  `${e.tagName}.${e.className} ${e.scrollWidth}>${e.clientWidth}`,
              ),
          ),
      ),
    )
    .toEqual([]);
}

for (const scheme of ["light", "dark"] as const) {
  for (const width of [360, 320]) {
    test(`Compare stacked blocks: run B is on screen (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      await stubCompare(page);
      await page.goto(`/videos/${VIDEO_ID}/compare`);

      const claims = page.getByRole("region", { name: "Claims comparison" });
      await expect(claims).toBeVisible();
      for (const name of REGIONS) {
        const region = page.getByRole("region", { name });
        await expect(region.getByRole("table")).toHaveCount(0);
        await expect(region.getByRole("columnheader")).toHaveCount(0);
        expect(await region.evaluate((el) => el.hasAttribute("tabindex"))).toBe(
          false,
        );
        // Both runs' labels, the wide headers' words.
        await expect(
          region.locator("dt", { hasText: A }).first(),
        ).toBeVisible();
        await expect(
          region.locator("dt", { hasText: B }).first(),
        ).toBeVisible();
      }
      const regions = page.locator("div[role=region][aria-label]");
      await expect(regions).toHaveCount(REGIONS.length);

      await expect(claims.getByText(/^ALPHA a long claim/)).toBeVisible();
      await expect(claims.getByText(/^BETA a long claim/)).toBeVisible();
      await expect(claims.getByText("No claims in this window")).toHaveCount(2);

      // Text and labels of A and B, and every Seek button of both runs: on screen.
      await expectInsideViewport(regions.locator("dt, dd, li, p"), width);
      const seeks = regions.getByRole("button", { name: /^Seek to / });
      await expect(
        claims.getByRole("button", { name: "Seek to 1:15" }),
      ).toHaveCount(1);
      await expect(
        claims.getByRole("button", { name: "Seek to 1:30" }),
      ).toHaveCount(1);
      await expect(seeks).not.toHaveCount(0);
      await expectInsideViewport(seeks, width);
      await expectNoSidewaysScroll(page, regions);

      // Each Seek button has a 44 x 44 px hit area (the ::after of .timestamp).
      await expect
        .poll(() =>
          seeks.evaluateAll((els) =>
            els.every((el) => {
              const s = getComputedStyle(el, "::after");
              return parseFloat(s.width) >= 44 && parseFloat(s.height) >= 44;
            }),
          ),
        )
        .toBe(true);

      // One card per window; A's block sits above B's, at the same left edge.
      const cards = claims.locator("li.compare__card");
      await expect(cards).toHaveCount(3);
      await expect
        .poll(() =>
          cards.first().evaluate((card) => {
            const [a, b] = Array.from(
              card.querySelectorAll(":scope > dl > div"),
            );
            if (!a || !b) return false;
            const ra = a.getBoundingClientRect();
            const rb = b.getBoundingClientRect();
            return rb.top >= ra.bottom - 1 && Math.abs(ra.left - rb.left) < 1;
          }),
        )
        .toBe(true);
    });
  }
}

test("Compare: from 640 px up the tables keep their headers", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 900 });
  await stubCompare(page);
  await page.goto(`/videos/${VIDEO_ID}/compare`);
  const claims = page.getByRole("region", { name: "Claims comparison" });
  await expect(claims.getByRole("columnheader")).toHaveText([
    "Time window",
    A,
    B,
  ]);
  await expect(
    page
      .getByRole("region", { name: "Run details table" })
      .getByRole("columnheader"),
  ).toHaveText(["Field", A, B]);
  await expect(page.locator("li.compare__card")).toHaveCount(0);
  expect(await claims.getAttribute("tabindex")).toBe("0");

  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(page.getByRole("table")).toHaveCount(REGIONS.length);
  await expect(claims.getByRole("columnheader")).toHaveCount(3);
});

test("Compare: the layout follows the width without a reload", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await stubCompare(page);
  await page.goto(`/videos/${VIDEO_ID}/compare`);
  const claims = page.getByRole("region", { name: "Claims comparison" });
  await expect(claims.getByRole("table")).toHaveCount(1);
  await page.setViewportSize({ width: 639, height: 900 });
  await expect(claims.getByRole("table")).toHaveCount(0);
  await expect(claims.locator("li.compare__card")).toHaveCount(3);
  await page.setViewportSize({ width: 640, height: 900 });
  await expect(claims.getByRole("table")).toHaveCount(1);
});
