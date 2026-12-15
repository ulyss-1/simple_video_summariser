import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./fixtures/offline.ts";

// #236: open Recently deleted from the nav and restore one row with the
// keyboard only. #466 item 1: below 640 px every row is a stacked card, so
// Restore and Confirm restore are on screen without sideways scroll; from 640 px
// up the table is unchanged. Offline: /api/** is stubbed with page.route.
//
// Geometry is asserted as behaviour (inside the viewport, no sideways scroll, 44 px
// targets, no word split in a short label), never as a pixel width of a font-
// dependent box, and every reading is polled (no sleeps).
const ID = "aaaaaaaaaa1";

function row(id: string, over: Record<string, unknown> = {}) {
  return {
    video_id: id,
    title: "Gone video",
    channel_id: null,
    channel_title: "Some channel",
    deleted_at: "2026-10-01T12:00:00Z",
    restorable: true,
    ...over,
  };
}

interface Stub {
  bodies: unknown[];
}

async function stubDeleted(
  page: Page,
  initial: Record<string, unknown>[],
): Promise<Stub> {
  const stub: Stub = { bodies: [] };
  let rows = initial;
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && path === "/api/videos") {
      const body = request.postDataJSON() as { url: string };
      stub.bodies.push(body);
      return route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          created: true,
          video_id: body.url,
          job_id: 1,
          state: "queued",
        }),
      });
    }
    const body =
      path === "/api/deleted-videos"
        ? { items: rows, total: rows.length }
        : { items: [], total: 0, offset: 0, limit: 50 };
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  void rows;
  rows = initial;
  return stub;
}

async function openFromNav(page: Page) {
  await page.goto("/");
  const nav = page.getByRole("link", { name: "Recently deleted" });
  await nav.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { level: 1, name: "Recently deleted" }),
  ).toBeVisible();
}

for (const [width, height] of [
  [1280, 720],
  [360, 900],
] as const) {
  test(`restores a deleted video with the keyboard only (${width}px)`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height });
    const stub = await stubDeleted(page, [row(ID)]);
    await openFromNav(page);

    const restore = page.getByRole("button", { name: "Restore Gone video" });
    await restore.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "Confirm restore" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");

    await expect(
      page.getByText("Restored Gone video: processing again", { exact: true }),
    ).toBeFocused();
    expect(stub.bodies).toEqual([{ url: ID }]);
  });
}

const region = (page: Page) =>
  page.getByRole("region", { name: "Deleted videos" });

/** The locator's box lies inside the viewport (x in [0, width]) and the region's box. One polled reading. */
async function expectInsideViewport(page: Page, l: Locator) {
  await expect(l).toBeVisible();
  await expect
    .poll(async () => {
      const vw = page.viewportSize()?.width ?? 0;
      const b = await l.boundingBox();
      const r = await region(page).boundingBox();
      if (b === null || r === null) return null;
      return {
        inViewport: b.x >= 0 && b.x + b.width <= vw,
        inRegion: b.x >= r.x && b.x + b.width <= r.x + r.width,
      };
    })
    .toEqual({ inViewport: true, inRegion: true });
}

/** The page does not scroll sideways, and neither the region nor anything in it does. */
async function expectNoSidewaysScroll(page: Page) {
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
      region(page).evaluate(
        (el) =>
          [el, ...Array.from(el.querySelectorAll("*"))].filter(
            (e) => e.scrollWidth > e.clientWidth,
          ).length,
      ),
    )
    .toBe(0);
}

/** Every button and link in the scope is at least 44 x 44 px. */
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

/** The label is one line: its Range has a single client rect. */
async function expectOneLine(l: Locator) {
  await expect(l).toBeVisible();
  await expect
    .poll(() =>
      l.evaluate((el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return range.getClientRects().length;
      }),
    )
    .toBe(1);
}

/** No word of a short fact (labels, channel, time, action text) is cut inside itself: every token is on one line. */
async function expectNoTokenBreaks(page: Page) {
  await expect
    .poll(() =>
      region(page).evaluate((root) => {
        const bad: string[] = [];
        for (const el of Array.from(root.querySelectorAll("dt, dd, .btn"))) {
          if (el.closest(".deleted__confirm") !== null && el.tagName === "P")
            continue;
          const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
          for (let n = walker.nextNode(); n; n = walker.nextNode()) {
            const text = n.textContent ?? "";
            for (const m of text.matchAll(/\S+/g)) {
              const r = document.createRange();
              r.setStart(n, m.index);
              r.setEnd(n, m.index + m[0].length);
              if (r.getClientRects().length > 1) bad.push(m[0]);
            }
          }
        }
        return bad;
      }),
    )
    .toEqual([]);
}

const LONG_TITLE = Array.from({ length: 60 }, (_, i) => `word${i + 1}`).join(
  " ",
);
const NO_SPACES = "x".repeat(60);

const MIXED = [
  row("aaaaaaaaaa1", { title: LONG_TITLE }),
  row("aaaaaaaaaa2", { title: NO_SPACES }),
  row("aaaaaaaaaa3", {
    title: "No channel",
    channel_title: null,
    channel_id: null,
  }),
  row("aaaaaaaaaa4", { title: "Still stopping", restorable: false }),
  row("aaaaaaaaaa5", { title: "Plain title" }),
];

for (const scheme of ["light", "dark"] as const) {
  for (const width of [360, 320]) {
    test(`Recently deleted cards: Restore and its confirmation are on screen, nothing scrolls sideways (${scheme}, ${width}px)`, async ({
      page,
    }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await page.setViewportSize({ width, height: 900 });
      const stub = await stubDeleted(page, MIXED);
      await page.goto("/deleted");

      const r = region(page);
      await expect(r.getByRole("listitem")).toHaveCount(5);
      await expect(r.getByRole("table")).toHaveCount(0);
      await expect(r.getByRole("columnheader")).toHaveCount(0);
      expect(await r.evaluate((el) => el.hasAttribute("tabindex"))).toBe(false);
      await expect.poll(() => r.evaluate((el) => el.scrollLeft)).toBe(0);

      // The same locators as in the table mode find exactly one control each.
      const restoreLong = r.getByRole("button", {
        name: `Restore ${LONG_TITLE}`,
      });
      const restoreNoSpaces = r.getByRole("button", {
        name: `Restore ${NO_SPACES}`,
      });
      const restoreNoChannel = r.getByRole("button", {
        name: "Restore No channel",
      });
      const restorePlain = r.getByRole("button", {
        name: "Restore Plain title",
      });
      await expect(restoreLong).toHaveCount(1);
      await expect(restoreNoSpaces).toHaveCount(1);
      await expect(r.getByRole("button", { name: /^Restore / })).toHaveCount(4);
      await expect(r.getByText("Unknown channel")).toHaveCount(1);
      await expect(
        r.getByText("Still stopping its processing. Try again in a minute."),
      ).toHaveCount(1);

      for (const restore of [
        restoreLong,
        restoreNoSpaces,
        restoreNoChannel,
        restorePlain,
      ]) {
        await restore.scrollIntoViewIfNeeded();
        await expectInsideViewport(page, restore);
        await expectOneLine(restore);
      }
      await expectInsideViewport(page, r.getByText("Unknown channel"));
      await expectInsideViewport(
        page,
        r.getByText("Still stopping its processing. Try again in a minute."),
      );
      await expectNoSidewaysScroll(page);
      await expectTapTargets(r);
      await expectNoTokenBreaks(page);
      // Every long title wraps inside its card: the text node's box stays in the viewport.
      await expectInsideViewport(page, r.getByText(NO_SPACES, { exact: true }));

      // Open the confirmation on the longest title: Confirm and Cancel stay on screen.
      await restoreLong.click();
      const confirm = r.getByRole("button", { name: "Confirm restore" });
      await expect(confirm).toBeFocused();
      await expectInsideViewport(page, confirm);
      await expectInsideViewport(
        page,
        r.getByRole("button", { name: "Cancel", exact: true }),
      );
      await expectOneLine(confirm);
      await expectOneLine(
        r.getByRole("button", { name: "Cancel", exact: true }),
      );
      await expectNoSidewaysScroll(page);
      await expectTapTargets(r);

      await page.keyboard.press("Escape");
      await expect(restoreLong).toBeFocused();

      // Restore the one with no channel: the result and its link are on screen.
      await restoreNoChannel.click();
      await r.getByRole("button", { name: "Confirm restore" }).click();
      const open = r.getByRole("link", { name: "Open video" });
      await expect(open).toHaveCount(1);
      await expectInsideViewport(page, open);
      await expectInsideViewport(
        page,
        r.getByText("Restored: processing again"),
      );
      await expectTapTargets(r);
      await expectNoSidewaysScroll(page);
      expect(stub.bodies).toEqual([{ url: "aaaaaaaaaa3" }]);
    });
  }
}

for (const width of [640, 1280]) {
  test(`Recently deleted table is unchanged from 640 px up (${width}px)`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await stubDeleted(page, [row("aaaaaaaaaa1", { title: "Gone video" })]);
    await page.goto("/deleted");
    const table = region(page).getByRole("table");
    await expect(table).toHaveCount(1);
    await expect(table.getByRole("columnheader")).toHaveText([
      "Title",
      "Channel",
      "Deleted",
      "Action",
    ]);
    await expect(region(page).getByRole("listitem")).toHaveCount(0);
    await expect(
      table.getByRole("button", { name: "Restore Gone video" }),
    ).toHaveCount(1);
    expect(await region(page).getAttribute("tabindex")).toBe("0");
  });
}

test("an open confirmation survives the window crossing 640 px both ways", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 900 });
  await stubDeleted(page, [row(ID)]);
  await page.goto("/deleted");
  await page.getByRole("button", { name: "Restore Gone video" }).click();
  const confirm = page.getByRole("button", { name: "Confirm restore" });
  await expect(confirm).toBeFocused();

  await page.setViewportSize({ width: 900, height: 900 });
  await expect(region(page).getByRole("table")).toHaveCount(1);
  await expect(confirm).toHaveCount(1);
  await expect(confirm).toBeFocused();

  await page.setViewportSize({ width: 360, height: 900 });
  await expect(region(page).getByRole("table")).toHaveCount(0);
  await expect(confirm).toHaveCount(1);
  await expect(confirm).toBeFocused();
  await expectInsideViewport(page, confirm);

  await page.keyboard.press("Escape");
  await expect(confirm).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Restore Gone video" }),
  ).toBeFocused();
});
