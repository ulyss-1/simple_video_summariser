import { expect, test } from "./fixtures/offline.ts";

// #452: the Library filter panel and the sortable headers, keyboard only.
// Offline: /api/** is stubbed with page.route.
const channels = Array.from({ length: 30 }, (_, i) => ({
  channel_id: "UC" + String(i).padStart(2, "0").repeat(11),
  title: `Channel ${String(i + 1).padStart(2, "0")}`,
  youtube_title: `Channel ${String(i + 1).padStart(2, "0")}`,
  custom_title: null,
  video_count: 2,
  active: true,
  added_at: "2026-09-01T00:00:00Z",
  decoded_count: 0,
  has_logo: false,
  youtube_video_count: null,
  youtube_checked_at: null,
  handle: null,
}));

const video = (
  n: number,
  channel: (typeof channels)[number],
  status = "done",
) => ({
  video_id: `v${String(n).padStart(10, "0")}`,
  title: `Video ${n} of ${channel.title}`,
  channel_id: channel.channel_id,
  channel_title: channel.title,
  published_at: "2026-09-01T12:00:00Z",
  duration_sec: 60,
  latest_analysis_at: null,
  has_transcript: false,
  origin: "manual",
  unavailable: null,
  status,
  active_job: null,
  last_failure: null,
  last_cancelled: null,
});

test("ticks two channels and a status, reloads, and sorts by Title with the keyboard", async ({
  page,
}) => {
  const requests: URL[] = [];
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = { items: [], total: 0, offset: 0, limit: 50 };
    if (url.pathname === "/api/channels") {
      body = { items: channels, total: channels.length, offset: 0, limit: 200 };
    } else if (url.pathname === "/api/videos") {
      requests.push(url);
      const wanted = url.searchParams.getAll("channel");
      const rows = channels
        .filter((c) => wanted.length === 0 || wanted.includes(c.channel_id))
        .map((c, i) =>
          video(i + 1, c, url.searchParams.has("status") ? "failed" : "done"),
        );
      body = { items: rows, total: rows.length, offset: 0, limit: 50 };
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });

  await page.goto("/");
  const filter = page.getByRole("button", { name: "Filter" });
  await filter.focus();
  await page.keyboard.press("Enter");
  await expect(filter).toHaveAttribute("aria-expanded", "true");
  // Wait for each tick to land before the next: a tick updates the URL and re-renders
  // the panel, and a Space sent while that is pending can hit a stale element.
  for (const name of ["Channel 02", "Channel 05", "Failed"]) {
    const box = page.getByRole("checkbox", { name, exact: true });
    await box.focus();
    await page.keyboard.press("Space");
    await expect(box).toBeChecked();
  }

  await expect(page.getByRole("button", { name: "Filter (3)" })).toBeVisible();
  await expect(
    page.getByRole("link", { name: /^Video \d+ of Channel/ }),
  ).toHaveCount(2);
  const sent = requests[requests.length - 1] as URL;
  expect(sent.searchParams.getAll("channel")).toEqual([
    channels[1]?.channel_id,
    channels[4]?.channel_id,
  ]);
  expect(sent.searchParams.getAll("status")).toEqual(["failed"]);

  await page.reload();
  await expect(page.getByRole("button", { name: "Filter (3)" })).toBeVisible();
  await page.getByRole("button", { name: "Filter (3)" }).click();
  await expect(
    page.getByRole("checkbox", { name: "Channel 02", exact: true }),
  ).toBeChecked();
  await expect(
    page.getByRole("checkbox", { name: "Channel 05", exact: true }),
  ).toBeChecked();
  await expect(
    page.getByRole("checkbox", { name: "Failed", exact: true }),
  ).toBeChecked();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Sort by Title ascending" }).focus();
  await page.keyboard.press("Enter");
  await expect
    .poll(() => (requests[requests.length - 1] as URL).search)
    .toContain("sort=title&order=asc");
  await page.getByRole("button", { name: "Sort by Title descending" }).focus();
  await page.keyboard.press("Enter");
  await expect
    .poll(() => (requests[requests.length - 1] as URL).search)
    .toContain("sort=title&order=desc");
  expect(
    (requests[requests.length - 1] as URL).searchParams.getAll("channel"),
  ).toHaveLength(2);
});
