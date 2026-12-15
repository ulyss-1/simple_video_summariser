import { stubEmbed } from "./fixtures/embedStub.ts";
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #460: a control that only changes how a list is shown keeps the window scroll
// position; paging lands with the top of the list in view. Offline: /api/** is
// stubbed with page.route. Each stub puts the request's query string into the
// row text, so "the new rows are shown" is observable without a sleep.
test.use({ viewport: { width: 1280, height: 500 } });

const ROWS = 30;
const chan = (i: number) => ({
  channel_id: "UC" + String(i).padStart(2, "0").repeat(11),
  title: `Channel ${String(i).padStart(2, "0")}`,
  youtube_title: `Channel ${String(i).padStart(2, "0")}`,
  custom_title: null,
  video_count: (i * 7) % 11,
  active: i % 2 === 0,
  added_at: "2026-09-01T00:00:00Z",
  decoded_count: 0,
  has_logo: false,
  youtube_video_count: null,
  youtube_checked_at: null,
  handle: null,
});
const channels = Array.from({ length: ROWS }, (_, i) => chan(i + 1));

const json = (body: unknown) => ({
  status: 200,
  contentType: "application/json",
  body: JSON.stringify(body),
});

// Scroll anchoring is switched off here. In default Chrome it moves scrollY by
// 44-60 px when content appears above the reader (the "Sort order" card gains a
// Reset button, filter chips appear), which is the better visible outcome: the
// reader's content stays put. The criterion is therefore "the reader's content
// stays put", measured as scrollY within 2 px with anchoring off, so the test
// sees only what the app does (a reset to the top), not the browser's adjustment.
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

/** Scrolls so `control` sits near the top edge of the viewport; returns that scrollY. */
async function arm(page: Page, control: Locator): Promise<number> {
  await control.evaluate((el) => {
    window.scrollTo(
      0,
      Math.max(0, el.getBoundingClientRect().top + window.scrollY - 60),
    );
  });
  const y = await scrollY(page);
  expect(y, "the page must be scrolled down before the press").toBeGreaterThan(
    100,
  );
  await expect(control).toBeInViewport();
  return y;
}

/** Scrolls to the bottom of the page, where the pagination buttons are. */
async function armAtEnd(page: Page, control: Locator) {
  await control.scrollIntoViewIfNeeded();
  await page.evaluate(() =>
    window.scrollTo(0, document.documentElement.scrollHeight),
  );
  expect(await scrollY(page), "the page must be scrolled down").toBeGreaterThan(
    100,
  );
  await expect(control).toBeInViewport();
}

async function expectKept(page: Page, before: number) {
  // Two frames first, so a reset scheduled after the render would already show.
  await page.evaluate(
    () =>
      new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
  );
  expect(Math.abs((await scrollY(page)) - before)).toBeLessThanOrEqual(2);
}

/**
 * The list top is on screen. `atTop` also requires it at the viewport top (what
 * showListTop does), which a plain scroll to the page top cannot satisfy.
 */
async function expectListTopInView(page: Page, top: Locator, atTop = false) {
  await expect(top).toBeVisible();
  await expect
    .poll(
      async () => {
        const t = await top.evaluate((el) => el.getBoundingClientRect().top);
        const h = await page.evaluate(() => innerHeight);
        // Chromium rounds scrollY, so a heading placed at the top can sit at -0.5.
        return atTop ? t >= -1 && t <= 2 : t >= 0 && t < h;
      },
      { timeout: 5000 },
    )
    .toBe(true);
}

/**
 * Presses a control from a scrolled page: waits for the URL to change and for the
 * first row to show new text, then checks the scroll position did not move.
 */
async function pressKeeps(
  page: Page,
  control: Locator,
  firstRow: Locator,
  act: () => Promise<unknown> = () =>
    control.click({ position: { x: 4, y: 4 } }),
) {
  const url = page.url();
  const row = await firstRow.innerText();
  const before = await arm(page, control);
  await act();
  await expect(page).not.toHaveURL(url);
  await expect(firstRow).not.toHaveText(row);
  await expectKept(page, before);
}

// ---------------------------------------------------------------- Library

async function stubLibrary(page: Page) {
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/channels") {
      return route.fulfill(
        json({ items: channels, total: ROWS, offset: 0, limit: 200 }),
      );
    }
    if (url.pathname === "/api/videos") {
      const offset = Number(url.searchParams.get("offset") ?? 0);
      const items = Array.from({ length: offset >= 90 ? 0 : ROWS }, (_, i) => ({
        video_id: `v${String(offset + i + 1).padStart(10, "0")}`,
        title: `Row ${offset + i + 1} ?${url.searchParams.toString()}`,
        channel_id: channels[i]?.channel_id ?? null,
        channel_title: channels[i]?.title ?? null,
        published_at: "2026-09-01T12:00:00Z",
        duration_sec: 60,
        latest_analysis_at: null,
        has_transcript: false,
        origin: "manual",
        unavailable: null,
        status: "done",
        active_job: null,
        last_failure: null,
        last_cancelled: null,
      }));
      return route.fulfill(json({ items, total: 90, offset, limit: 50 }));
    }
    return route.fulfill(json({ items: [], total: 0, offset: 0, limit: 50 }));
  });
}

const libraryRow = (page: Page) =>
  page.getByRole("link", { name: /^Row \d+ \?/ }).first();

test("Library: sort headers keep the scroll position, first press and flip", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  const header = (name: string) =>
    page.getByRole("region", { name: "Videos" }).getByRole("button", { name });
  for (const name of [
    "Sort by Title ascending",
    "Sort by Title descending",
    "Sort by Channel ascending",
    "Sort by Channel descending",
    "Sort by Status ascending",
    "Sort by Status descending",
    "Sort by Published descending",
    "Sort by Published ascending",
  ]) {
    await pressKeeps(page, header(name), libraryRow(page));
  }
});

test("Library: move, remove and reset sort keep the scroll position", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto(
    "/?sort=title&order=asc&sort=channel&order=asc&sort=status&order=asc",
  );
  await expect(libraryRow(page)).toBeVisible();
  const order = page.getByRole("group", { name: "Sort order" });
  await pressKeeps(
    page,
    order.getByRole("button", { name: "Move Channel earlier" }),
    libraryRow(page),
  );
  await pressKeeps(
    page,
    order.getByRole("button", { name: "Move Title later" }),
    libraryRow(page),
  );
  await pressKeeps(
    page,
    order.getByRole("button", { name: /^Remove .* from sort order$/ }).last(),
    libraryRow(page),
  );
  await pressKeeps(
    page,
    order.getByRole("button", { name: "Reset sort to Published descending" }),
    libraryRow(page),
  );
});

test("Library: From and To dates keep the scroll position, typed and cleared", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  for (const label of ["From", "To"]) {
    const input = page.getByLabel(label, { exact: true });
    await pressKeeps(page, input, libraryRow(page), () =>
      input.fill("2026-09-02"),
    );
    await pressKeeps(page, input, libraryRow(page), () => input.fill(""));
  }
});

test("Library: channel and status filters, clears and the row channel button keep the scroll position", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  await page.getByRole("button", { name: "Filter" }).click();
  const panel = page.getByRole("group", { name: "Filter videos" });
  await expect(panel).toBeVisible();
  const box = (name: string) =>
    panel.getByRole("checkbox", { name, exact: true });

  for (const name of ["Channel 03", "Failed"]) {
    await pressKeeps(page, box(name), libraryRow(page), () =>
      box(name).click(),
    );
    await pressKeeps(page, box(name), libraryRow(page), () =>
      box(name).click(),
    );
  }
  await box("Channel 03").click();
  await expect(box("Channel 03")).toBeChecked();
  await box("Failed").click();
  await expect(box("Failed")).toBeChecked();
  await expect(page.getByRole("button", { name: "Filter (2)" })).toBeVisible();
  await expect(libraryRow(page)).toContainText("status=failed");

  const clear = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await pressKeeps(
    page,
    clear("Clear channels and statuses"),
    libraryRow(page),
  );
  await box("Channel 03").click();
  await expect(box("Channel 03")).toBeChecked();
  await box("Failed").click();
  await expect(box("Failed")).toBeChecked();
  await expect(libraryRow(page)).toContainText("status=failed");
  await page.getByRole("button", { name: "Filter (2)" }).click();
  await expect(panel).toBeHidden();
  await pressKeeps(page, clear("Clear channels"), libraryRow(page));
  await pressKeeps(page, clear("Clear status"), libraryRow(page));

  // "Clear all filters" and the per-row channel button.
  await page.goto("/?from=2026-09-01&status=failed");
  await expect(libraryRow(page)).toBeVisible();
  await pressKeeps(page, clear("Clear all filters"), libraryRow(page));
  const rowChannel = page
    .getByRole("region", { name: "Videos" })
    .getByRole("button", { name: "Channel 20" });
  await pressKeeps(page, rowChannel, libraryRow(page));
  await expect(page).toHaveURL(/channel=UC/);
});

test("Library: Previous, Next and the last-page link end with the top of the table in view", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  const table = page.getByRole("region", { name: "Videos" });
  const nav = page.getByRole("navigation", { name: "Pagination" });
  await armAtEnd(page, nav.getByRole("button", { name: "Next" }));
  await nav.getByRole("button", { name: "Next" }).click();
  await expect(page).toHaveURL(/page=2/);
  await expect(libraryRow(page)).toContainText("offset=50");
  await expectListTopInView(page, table);
  await armAtEnd(page, nav.getByRole("button", { name: "Previous" }));
  await nav.getByRole("button", { name: "Previous" }).click();
  await expect(page).not.toHaveURL(/page=2/);
  await expect(libraryRow(page)).toContainText("offset=0");
  await expectListTopInView(page, table);
  await page.goto("/?page=9");
  const last = page.getByRole("link", { name: "Go to the last page" });
  // A past-the-end page has no rows, so there is nothing to scroll; the link still lands on the list.
  await last.click();
  await expect(page).toHaveURL(/page=2/);
  await expectListTopInView(page, table);
});

// --------------------------------------------------------------- Channels

/** The control inside a wrapping <label class="field">: its name includes every option text. */
const field = (page: Page, label: string, tag: "input" | "select") =>
  page.locator("label.field", { hasText: label }).locator(tag);

test("Channels: search, Show, Sort by, Order and Clear all keep the scroll position", async ({
  page,
}) => {
  await page.route("**/api/**", (route) =>
    route.fulfill(
      json({ items: channels, total: ROWS, offset: 0, limit: 200 }),
    ),
  );
  await page.goto("/channels");
  const list = page.getByRole("list", { name: "Channels" });
  await expect(list.getByRole("listitem")).toHaveCount(ROWS);

  const search = field(page, "Search channels", "input");
  const show = field(page, "Show", "select");
  const sort = field(page, "Sort by", "select");
  const order = field(page, "Order", "select");

  // The whole list is the "row": any change of rows or order shows in its text.
  await pressKeeps(page, show, list, () => show.selectOption("yes"));
  await pressKeeps(page, sort, list, () => sort.selectOption("videos"));
  await expect(order).toBeVisible();
  await pressKeeps(page, order, list, () => order.selectOption("asc"));
  await pressKeeps(
    page,
    page.getByRole("button", { name: "Clear all filters" }),
    list,
  );

  // Typing replaces the history entry on every keystroke; the box keeps focus.
  const before = await arm(page, search);
  await search.focus();
  const text = "Channel 2";
  for (const [i, ch] of [...text].entries()) {
    await page.keyboard.type(ch);
    await expect(search).toHaveValue(text.slice(0, i + 1));
    await expect(search).toBeFocused();
    await expectKept(page, before);
  }
  await expect(page).toHaveURL(/q=Channel(\+|%20)2/);
  await expect(list.getByRole("listitem")).toHaveCount(10);
  await expectKept(page, before);
});

// -------------------------------------------------------------------- Ops

async function stubOps(page: Page) {
  const attention = Array.from({ length: 30 }, (_, i) => ({
    channel_id: "UC" + String(i).padStart(2, "0").repeat(11),
    title: `Failing ${i}`,
    poll_failing_since: "2026-10-02T00:00:00Z",
    poll_failures: 3,
    last_poll_err: "failed",
    feed_gap_detected_at: null,
    feed_gap_reason: null,
  }));
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/healthz") {
      return route.fulfill(json({ status: "ok", queue: {} }));
    }
    if (url.pathname === "/api/ops/channels") {
      return route.fulfill(json({ items: attention }));
    }
    if (url.pathname === "/api/ops/jobs") {
      // The kind filter has no jobs here, so "Reset filters" is on screen.
      const empty = url.searchParams.has("kind");
      const before = Number(url.searchParams.get("before_id") ?? 1000);
      const items = Array.from({ length: empty ? 0 : 20 }, (_, i) => ({
        id: before - i,
        video_id: `v${String(before - i).padStart(10, "0")}`,
        video_title: `Job ${before - i} ?${url.searchParams.toString()}`,
        kind: "ingest",
        dedupe_key: "k",
        state: "dead",
        priority: 0,
        attempts: 3,
        error_class: "TOOL_FAILURE",
        last_error: "boom",
        run_after: "2026-10-01T12:00:00Z",
        locked_by: null,
        cancel_overdue: false,
        heartbeat_at: null,
        finished_at: "2026-10-01T23:30:00Z",
        created_at: "2026-09-30T08:05:00Z",
        progress: null,
      }));
      return route.fulfill(
        json({ items, next_before_id: empty ? null : before - 20 }),
      );
    }
    return route.fulfill(json({ items: [], total: 0, offset: 0, limit: 50 }));
  });
}

test("Ops: the job filters and Reset filters keep the scroll position; paging shows the top of the jobs list", async ({
  page,
}) => {
  await stubOps(page);
  await page.goto("/ops");
  const job = page.getByRole("link", { name: /^Job \d+ \?/ }).first();
  await expect(job).toBeVisible();
  const select = (label: string) =>
    page.locator("div.field", { hasText: label }).locator("select");

  await pressKeeps(page, select("State"), job, () =>
    select("State").selectOption("pending"),
  );
  await pressKeeps(page, select("State"), job, () =>
    select("State").selectOption("dead"),
  );
  await pressKeeps(page, select("Error class"), job, () =>
    select("Error class").selectOption({ index: 1 }),
  );
  await pressKeeps(page, select("Error class"), job, () =>
    select("Error class").selectOption({ index: 0 }),
  );
  // An empty result, then the Reset filters button.
  const empty = page.getByText("No jobs match these filters");
  const url = page.url();
  await arm(page, select("Kind"));
  await select("Kind").selectOption("ingest");
  await expect(page).not.toHaveURL(url);
  await expect(empty).toBeVisible();
  const reset = page.getByRole("button", { name: "Reset filters" });
  const beforeReset = await arm(page, reset);
  const emptyUrl = page.url();
  await reset.click();
  await expect(page).not.toHaveURL(emptyUrl);
  await expect(job).toBeVisible();
  await expectKept(page, beforeReset);

  // Paging: the Jobs heading, the top of the jobs list, is in view.
  const heading = page.getByRole("heading", { name: "Jobs" });
  const nav = page.getByRole("navigation", { name: "Pagination" });
  await armAtEnd(page, nav.getByRole("button", { name: "Older" }));
  await nav.getByRole("button", { name: "Older" }).click();
  await expect(job).toContainText("before_id=980");
  await expectListTopInView(page, heading);
  await armAtEnd(page, nav.getByRole("button", { name: "Newest" }));
  await nav.getByRole("button", { name: "Newest" }).click();
  await expect(job).not.toContainText("before_id=980");
  await expectListTopInView(page, heading);
});

// ------------------------------------------------------ Recently deleted

test("Recently deleted: Previous, Next and the last-page link show the top of the list", async ({
  page,
}) => {
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== "/api/deleted-videos") {
      return route.fulfill(json({ items: [], total: 0, offset: 0, limit: 50 }));
    }
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const items = Array.from({ length: offset >= 120 ? 0 : 50 }, (_, i) => ({
      video_id: `aaaaaaaa${String(i).padStart(3, "0")}`,
      title: `Gone ${offset + i} ?${url.searchParams.toString()}`,
      channel_id: null,
      channel_title: "Some channel",
      deleted_at: "2026-10-01T12:00:00Z",
      restorable: true,
    }));
    return route.fulfill(json({ items, total: 120 }));
  });
  await page.goto("/deleted");
  const first = page.getByText(/^Gone \d+ \?/).first();
  await expect(first).toBeVisible();
  const results = page.getByRole("status", { name: "Results" });
  const nav = page.getByRole("navigation", { name: "Pagination" });
  await armAtEnd(page, nav.getByRole("button", { name: "Next" }));
  await nav.getByRole("button", { name: "Next" }).click();
  await expect(page).toHaveURL(/page=2/);
  await expect(first).toContainText("offset=50");
  await expectListTopInView(page, results, true);
  await armAtEnd(page, nav.getByRole("button", { name: "Previous" }));
  await nav.getByRole("button", { name: "Previous" }).click();
  await expect(first).toContainText("offset=0");
  await expectListTopInView(page, results, true);

  await page.goto("/deleted?page=9");
  const last = page.getByRole("button", { name: /last page/i });
  await last.click();
  await expect(page).toHaveURL(/page=3/);
  await expectListTopInView(page, results);
});
// ----------------------------------------------------------------- Search

const SEARCH_CHANNEL = "UC" + "a".repeat(22);

/** `/api/search`: 20 hits a page, the request's query string in each title; two pages. */
async function stubSearch(page: Page) {
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/channels") {
      return route.fulfill(
        json({
          items: [{ ...chan(1), channel_id: SEARCH_CHANNEL, title: "Chan A" }],
          total: 1,
          offset: 0,
          limit: 200,
        }),
      );
    }
    if (url.pathname !== "/api/search") {
      return route.fulfill(json({ items: [], total: 0, offset: 0, limit: 50 }));
    }
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const results = Array.from({ length: 20 }, (_, i) => ({
      video_id: `v${String(offset + i + 1).padStart(10, "0")}`,
      title: `Hit ${offset + i + 1} ?${url.searchParams.toString()}`,
      channel_id: SEARCH_CHANNEL,
      channel_title: "Chan A",
      published_at: "2026-09-01T12:00:00Z",
      duration_sec: 60,
      unavailable: null,
      transcript_source: "whisper",
      matched_in: ["transcript"],
      channel_match: null,
      channel_handle_match: null,
      excerpts: [
        { spans: [{ text: `excerpt ${i}`, match: false }], start_sec: null },
      ],
    }));
    return route.fulfill(
      json({ results, limit: 20, offset, has_more: offset < 20 }),
    );
  });
}

const searchHit = (page: Page) =>
  page.getByRole("link", { name: /^Hit \d+ \?/ }).first();
const searchNav = (page: Page) =>
  page.getByRole("navigation", { name: "Pagination" });

// #477: Next and Previous land with the Results heading at the viewport top, at both
// widths and with a channel filter (the chip row sits above the heading).
for (const [label, width, query] of [
  ["1280 px", 1280, "/search?q=x"],
  ["360 px", 360, "/search?q=x"],
  [
    "1280 px with a channel filter",
    1280,
    `/search?q=x&channel=${SEARCH_CHANNEL}`,
  ],
  [
    "360 px with a channel filter",
    360,
    `/search?q=x&channel=${SEARCH_CHANNEL}`,
  ],
] as const) {
  test(`Search: Next and Previous end with the focused Results heading at the viewport top (${label})`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 500 });
    await stubSearch(page);
    await page.goto(query);
    const hit = searchHit(page);
    await expect(hit).toContainText("offset=0");
    const heading = page.getByRole("heading", { name: "Results" });
    const next = searchNav(page).getByRole("button", { name: "Next" });
    const previous = searchNav(page).getByRole("button", { name: "Previous" });

    await armAtEnd(page, next);
    await next.click();
    await expect(page).toHaveURL(/page=2/);
    await expect(hit).toContainText("offset=20");
    await expect(heading).toBeFocused();
    await expectListTopInView(page, heading, true);

    await armAtEnd(page, previous);
    await previous.click();
    await expect(page).not.toHaveURL(/page=2/);
    await expect(hit).toContainText("offset=0");
    await expect(heading).toBeFocused();
    await expectListTopInView(page, heading, true);
  });
}

test("Search: a submit from a scrolled query lands with the Results heading at the viewport top", async ({
  page,
}) => {
  await stubSearch(page);
  await page.goto("/search?q=a");
  const hit = searchHit(page);
  await expect(hit).toContainText("q=a");
  const box = page.getByRole("searchbox");
  await arm(page, box);
  await box.fill("b");
  await box.press("Enter");
  await expect(page).toHaveURL(/\?q=b$/);
  await expect(hit).toContainText("q=b");
  await expectListTopInView(
    page,
    page.getByRole("heading", { name: "Results" }),
    true,
  );
});

test("Search: the first submit from the idle page lands with the Results heading at the viewport top", async ({
  page,
}) => {
  await stubSearch(page);
  await page.goto("/search");
  await page.getByRole("searchbox").fill("hello");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page).toHaveURL(/q=hello/);
  await expect(searchHit(page)).toContainText("q=hello");
  await expectListTopInView(
    page,
    page.getByRole("heading", { name: "Results" }),
    true,
  );
});

test("Search: submitting the unchanged query changes nothing", async ({
  page,
}) => {
  const searches: string[] = [];
  await stubSearch(page);
  page.on("request", (r) => {
    if (new URL(r.url()).pathname === "/api/search") searches.push(r.url());
  });
  await page.goto("/search?q=a");
  await expect(searchHit(page)).toContainText("q=a");
  const box = page.getByRole("searchbox");
  const before = await arm(page, box);
  const requests = searches.length;
  await box.press("Enter");
  // Two frames first, so a scroll scheduled after the submit would already show.
  await expectKept(page, before);
  expect(page.url()).toMatch(/\?q=a$/);
  expect(searches).toHaveLength(requests);
});

test("Search: Back after Next restores the page-1 position and Forward the page-2 one", async ({
  page,
}) => {
  await stubSearch(page);
  await page.goto("/search?q=x");
  const hit = searchHit(page);
  await expect(hit).toContainText("offset=0");
  const heading = page.getByRole("heading", { name: "Results" });
  const next = searchNav(page).getByRole("button", { name: "Next" });
  await armAtEnd(page, next);
  const onPage1 = await scrollY(page);
  await next.click();
  await expect(hit).toContainText("offset=20");
  await expectListTopInView(page, heading, true);
  const onPage2 = await scrollY(page);

  await page.goBack();
  await expect(page).not.toHaveURL(/page=2/);
  await expect(hit).toContainText("offset=0");
  await expect
    .poll(async () => Math.abs((await scrollY(page)) - onPage1), {
      timeout: 5000,
    })
    .toBeLessThanOrEqual(2);

  await page.goForward();
  await expect(page).toHaveURL(/page=2/);
  await expect(hit).toContainText("offset=20");
  await expect
    .poll(async () => Math.abs((await scrollY(page)) - onPage2), {
      timeout: 5000,
    })
    .toBeLessThanOrEqual(2);
});
// ------------------------------------------------------------- Transcript

const VIDEO = "dQw4w9WgXcQ";
const notFound = {
  status: 404,
  contentType: "application/json",
  body: '{"detail":"video not found"}',
};

test("Transcript: paging ends with the focused Segments heading in view", async ({
  page,
}) => {
  await stubEmbed(page, "ready");
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== `/api/videos/${VIDEO}/transcript`) {
      return route.fulfill(notFound);
    }
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const segments = Array.from(
      { length: Math.min(200, 450 - offset) },
      (_, i) => ({
        index: offset + i,
        start: (offset + i) * 3,
        text: `Segment ${offset + i} ?${url.searchParams.toString()}`,
        speaker: null,
      }),
    );
    return route.fulfill(
      json({
        transcript_id: 1,
        source: "captions",
        language: "en",
        total_segments: 450,
        segments,
      }),
    );
  });
  await page.goto(`/videos/${VIDEO}/transcript`);
  const first = page.getByText(/^Segment \d+ \?/).first();
  await expect(first).toContainText("offset=0");
  const heading = page.getByRole("heading", { name: "Segments" });
  const nav = page.getByRole("navigation", { name: "Pagination" });
  await armAtEnd(page, nav.getByRole("button", { name: "Next" }));
  await nav.getByRole("button", { name: "Next" }).click();
  await expect(page).toHaveURL(/page=2/);
  await expect(first).toContainText("offset=200");
  await expect(heading).toBeFocused();
  await expectListTopInView(page, heading);
  await armAtEnd(page, nav.getByRole("button", { name: "Previous" }));
  await nav.getByRole("button", { name: "Previous" }).click();
  await expect(first).toContainText("offset=0");
  await expect(heading).toBeFocused();
  await expectListTopInView(page, heading);
});

// ---------------------------------------------------------------- Compare

test("Compare: the Analysis pickers and Swap keep the scroll position", async ({
  page,
}) => {
  await stubEmbed(page, "ready");
  const run = (id: number) => ({
    id,
    transcript_id: 1,
    transcript_source: "captions",
    chunk_strategy: "fixed",
    model: `model-${id}`,
    prompt_version: "v1",
    created_at: `2026-10-0${id}T08:09:10Z`,
    input_tokens: 1000,
    output_tokens: 200,
    cache_read_tokens: null,
    cache_write_tokens: null,
    calls: null,
    cost_usd: null,
    duration_ms: null,
    tldr: `TLDR of ${id}`,
    speaker_roster: null,
    topics: [],
    claims: Array.from({ length: 12 }, (_, i) => ({
      text: `Claim ${i} of ${id}`,
      speaker: "Ada",
      confidence: "high",
      start_sec: 10 + i,
      source_chunk_seq: 0,
    })),
    quotes: [],
  });
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== `/api/videos/${VIDEO}/analyses`) {
      return route.fulfill(notFound);
    }
    return route.fulfill(
      json({
        items: [run(4), run(3), run(2), run(1)],
        total: 4,
        limit: 50,
        offset: 0,
      }),
    );
  });
  await page.goto(`/videos/${VIDEO}/compare`);
  const picker = (name: string) =>
    page.locator("div.field", { hasText: name }).locator("select");
  const a = picker("Analysis A");
  const b = picker("Analysis B");
  await expect(a).toHaveValue("4");
  await expect(b).toHaveValue("3");

  const keeps = async (
    control: Locator,
    act: () => Promise<unknown>,
    done: () => Promise<unknown>,
  ) => {
    const before = await arm(page, control);
    await act();
    await done();
    await expectKept(page, before);
  };
  await keeps(
    a,
    () => a.selectOption("2"),
    async () => {
      await expect(page).toHaveURL(/a=2/);
      await expect(a).toHaveValue("2");
    },
  );
  await keeps(
    b,
    () => b.selectOption("1"),
    async () => {
      await expect(page).toHaveURL(/b=1/);
      await expect(b).toHaveValue("1");
    },
  );
  const swap = page.getByRole("button", { name: "Swap A and B" });
  await keeps(
    swap,
    () => swap.click(),
    async () => {
      await expect(a).toHaveValue("1");
      await expect(b).toHaveValue("2");
    },
  );
});

// ---------------------------------------------- Not list controls, unchanged

test("Navigating to another page starts at the top; Back restores the earlier scroll position", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  const title = page
    .getByRole("region", { name: "Videos" })
    .getByRole("button", { name: "Sort by Title ascending" });
  const leftAt = await arm(page, title);
  await title.click();
  await expect(page).toHaveURL(/sort=title/);
  await expect(libraryRow(page)).toContainText("sort=title");
  await expectKept(page, leftAt);

  // Move somewhere else on this entry, then Back: the earlier entry's position returns.
  await page.evaluate((y) => window.scrollTo(0, y + 300), leftAt);
  await page.goBack();
  await expect(page).not.toHaveURL(/sort=title/);
  await expect.poll(() => scrollY(page)).toBe(leftAt);

  // A link to another page starts at the top.
  const link = page.getByRole("link", { name: "Import a playlist" });
  await arm(page, link);
  await link.click();
  await expect(page).toHaveURL(/\/playlists\/import/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect.poll(() => scrollY(page), { timeout: 5000 }).toBe(0);
});

test("An invalid Library parameter is cleaned on load and the page stays at the top", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/?from=not-a-date&sort=bogus");
  await expect(libraryRow(page)).toBeVisible();
  await expect(page).not.toHaveURL(/from=/);
  await expect.poll(() => scrollY(page), { timeout: 5000 }).toBe(0);
});

test("A header press by keyboard leaves focus on that header button", async ({
  page,
}) => {
  await stubLibrary(page);
  await page.goto("/");
  await expect(libraryRow(page)).toBeVisible();
  const headers = page.getByRole("region", { name: "Videos" });
  await headers
    .getByRole("button", { name: "Sort by Title ascending" })
    .focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/sort=title/);
  await expect(
    headers.getByRole("button", { name: "Sort by Title descending" }),
  ).toBeFocused();
});
