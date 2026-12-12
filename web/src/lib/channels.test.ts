import { describe, expect, it } from "vitest";
import type { ChannelItem } from "../hooks/useChannels";
import { deleteConfirmText, unfollowConfirmText } from "./channelConfirm";
import {
  addedLine,
  channelTitle,
  orderChannels,
  youtubeLine,
} from "./channels";

const UC = "UC" + "a".repeat(22);

function item(over: Partial<ChannelItem> = {}): ChannelItem {
  return {
    channel_id: UC,
    title: "T",
    youtube_title: "T",
    custom_title: null,
    active: true,
    added_at: "2026-09-01T23:30:00Z",
    video_count: 3,
    decoded_count: 2,
    has_logo: false,
    youtube_video_count: 40,
    youtube_checked_at: "2026-09-02T10:00:00Z",
    ...over,
  };
}

describe("channelTitle", () => {
  it.each([
    ["Name", "Name"],
    ["", UC],
    [null, UC],
  ])("%j gives %s", (title, shown) => {
    expect(channelTitle(item({ title }))).toBe(shown);
  });
});

describe("orderChannels", () => {
  it("puts followed first and keeps the order inside each group", () => {
    const rows = ["1", "2", "3", "4"].map((n) =>
      item({ channel_id: n, active: n === "2" || n === "4" }),
    );
    expect(orderChannels(rows).map((c) => c.channel_id)).toEqual([
      "2",
      "4",
      "1",
      "3",
    ]);
  });
});

describe("addedLine", () => {
  it("uses the UTC date, singular and zero", () => {
    expect(addedLine(item({ video_count: 1, decoded_count: 0 }))).toBe(
      "Added 2026-09-01 · 1 video in the Library · decoded 0",
    );
    expect(addedLine(item({ video_count: 0 }))).toContain("0 videos");
  });
  it('says "Date unknown" when the date does not parse', () => {
    expect(addedLine(item({ added_at: "nope" }))).toMatch(
      /^Added Date unknown · /,
    );
  });
});

describe("youtubeLine", () => {
  it("shows count and date, including 0", () => {
    expect(youtubeLine(item())).toBe("40 on YouTube, checked 2026-09-02");
    expect(youtubeLine(item({ youtube_video_count: 0 }))).toBe(
      "0 on YouTube, checked 2026-09-02",
    );
  });
  it('is "not checked yet" when either value is missing or unparseable', () => {
    expect(youtubeLine(item({ youtube_video_count: null }))).toBe(
      "not checked yet",
    );
    expect(youtubeLine(item({ youtube_checked_at: null }))).toBe(
      "not checked yet",
    );
    expect(youtubeLine(item({ youtube_checked_at: "x" }))).toBe(
      "not checked yet",
    );
  });
});

describe("confirmation sentences", () => {
  it("unfollow, singular and plural", () => {
    expect(unfollowConfirmText("X", 1)).toContain(
      "Its 1 video stay in the Library.",
    );
    expect(unfollowConfirmText("X", 3)).toMatch(
      /^Stop following X\? Its 3 videos stay/,
    );
  });
  it("delete, with and without videos", () => {
    expect(deleteConfirmText("X", 0)).toBe(
      "Delete X? It has no videos in the Library.",
    );
    expect(deleteConfirmText("X", 2)).toMatch(
      /^Delete X and all 2 of its videos, including videos you added by URL\?/,
    );
  });
});
