import { describe, expect, it } from "vitest";
import type { ChannelItem } from "../hooks/useChannels";
import { deleteConfirmText, unfollowConfirmText } from "./channelConfirm";
import {
  addedLine,
  channelTitle,
  orderChannels,
  parseChannelsParams,
  toChannelsSearchParams,
  viewChannels,
  youtubeLine,
  EMPTY_CHANNELS_STATE,
  type ChannelsState,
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
    handle: null,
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
    expect(youtubeLine(item({ youtube_checked_at: null, handle: null }))).toBe(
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

const parse = (query: string, max?: number) =>
  parseChannelsParams(new URLSearchParams(query), max);
const state = (over: Partial<ChannelsState> = {}): ChannelsState => ({
  ...EMPTY_CHANNELS_STATE,
  ...over,
});

describe("parseChannelsParams", () => {
  it("reads no parameters as the default view", () => {
    expect(parse("")).toEqual({ state: EMPTY_CHANNELS_STATE, invalid: [] });
  });

  it("reads every valid key, in any order, and ignores unknown ones", () => {
    const want = {
      state: state({
        q: "news",
        followed: "yes",
        sort: "title",
        order: "desc",
      }),
      invalid: [],
    };
    expect(parse("sort=title&order=desc&followed=yes&q=news")).toEqual(want);
    expect(parse("q=news&x=1&order=desc&followed=yes&sort=title")).toEqual(
      want,
    );
  });

  it("gives each sort key its default direction", () => {
    for (const [sort, order] of [
      ["title", "asc"],
      ["added", "desc"],
      ["videos", "desc"],
      ["decoded", "desc"],
    ] as const)
      expect(parse(`sort=${sort}`).state).toEqual(state({ sort, order }));
  });

  it("keeps the spaces of a search text", () => {
    expect(parse("q=ai%20news%20").state.q).toBe("ai news ");
  });

  it.each([
    ["followed=yes&followed=no", ["followed"]],
    ["followed=maybe", ["followed"]],
    ["followed=Yes", ["followed"]],
    ["sort=Title", ["sort"]],
    ["order=up&sort=title", ["order"]],
    ["sort=title&sort=added", ["sort"]],
    ["q=", ["q"]],
    ["q=%20%20", ["q"]],
    ["q=a&q=b", ["q"]],
    ["q=abcdef", ["q"]],
    ["order=asc", ["order"]],
    ["sort=bogus&order=asc", ["sort", "order"]],
  ])("drops the bad key in %s", (query, invalid) => {
    const parsed = parse(query, 5);
    expect(parsed.invalid).toEqual(invalid);
    expect(parsed.state.q).toBeNull();
  });

  it("keeps the valid keys next to a bad one", () => {
    const parsed = parse("sort=bogus&followed=no");
    expect(parsed.invalid).toEqual(["sort"]);
    expect(parsed.state).toEqual(state({ followed: "no" }));
  });

  it("accepts a search text of exactly the cap", () => {
    expect(parse("q=abcde", 5)).toEqual({
      state: state({ q: "abcde" }),
      invalid: [],
    });
  });
});

describe("toChannelsSearchParams", () => {
  it("omits every default", () => {
    expect(toChannelsSearchParams(state()).toString()).toBe("");
    expect(
      toChannelsSearchParams(
        state({ sort: "added", order: "desc" }),
      ).toString(),
    ).toBe("sort=added");
    expect(
      toChannelsSearchParams(state({ sort: "title", order: "asc" })).toString(),
    ).toBe("sort=title");
  });

  it("keeps order only when it differs from the key's default", () => {
    expect(
      toChannelsSearchParams(
        state({ sort: "videos", order: "asc" }),
      ).toString(),
    ).toBe("sort=videos&order=asc");
  });

  it("round-trips a full state and a typed space", () => {
    const full = state({
      q: "ai news",
      followed: "yes",
      sort: "title",
      order: "desc",
    });
    const params = toChannelsSearchParams(full);
    expect(params.toString()).toBe(
      "q=ai+news&followed=yes&sort=title&order=desc",
    );
    expect(parseChannelsParams(params)).toEqual({ state: full, invalid: [] });
  });
});

describe("viewChannels", () => {
  const ids = (rows: ChannelItem[]) => rows.map((c) => c.channel_id);
  const a = item({
    channel_id: "a",
    title: "Bravo",
    active: false,
    added_at: "2026-01-01T00:00:00Z",
    video_count: 9,
    decoded_count: 1,
  });
  const b = item({
    channel_id: "b",
    title: "alpha",
    active: true,
    added_at: "2026-03-01T00:00:00Z",
    video_count: 10,
    decoded_count: 12,
  });
  const c = item({
    channel_id: "c",
    title: null,
    active: true,
    added_at: "2026-02-01T00:00:00Z",
    video_count: 2,
    decoded_count: 3,
  });
  const rows = [a, b, c];

  it("matches the handle, with or without the @, in any case", () => {
    const h = item({ channel_id: "h", title: "Science", handle: "@Veritasium" });
    const none = item({ channel_id: "n", title: "Science", handle: null });
    for (const q of ["veritas", "@veritas", "VERITASIUM"])
      expect(ids(viewChannels([h, none], state({ q })))).toEqual(["h"]);
  });

  it("matches a handle-only query through the new branch and counts it", () => {
    const h = item({ channel_id: "h", title: "Science", handle: "@zzzquux" });
    expect(h.title!.toLowerCase().includes("zzzquux")).toBe(false);
    expect(h.channel_id.toLowerCase().includes("zzzquux")).toBe(false);
    expect(viewChannels([h], state({ q: "zzzquux" }))).toHaveLength(1);
    expect(viewChannels([h], state({ q: "zzzquux", followed: "no" }))).toHaveLength(0);
  });

  it("keeps today's order without a sort", () => {
    expect(viewChannels(rows, state())).toEqual(orderChannels(rows));
  });

  it.each([
    ["title", "asc", ["b", "a", "c"]],
    ["title", "desc", ["c", "a", "b"]],
    ["added", "desc", ["b", "c", "a"]],
    ["added", "asc", ["a", "c", "b"]],
    ["videos", "desc", ["b", "a", "c"]],
    ["videos", "asc", ["c", "a", "b"]],
    ["decoded", "desc", ["b", "c", "a"]],
    ["decoded", "asc", ["a", "c", "b"]],
  ] as const)("sorts by %s %s as one flat list", (sort, order, want) => {
    expect(ids(viewChannels(rows, state({ sort, order })))).toEqual(want);
  });

  it("compares by code unit, so a lower-cased channel ID sorts among titles", () => {
    // "uc..." (the ID as title) sorts after "bravo", before nothing locale-based.
    const id = "UC" + "z".repeat(22);
    const view = viewChannels(
      [item({ channel_id: id, title: "" }), a],
      state({ sort: "title", order: "asc" }),
    );
    expect(ids(view)).toEqual(["a", id]);
  });

  it("breaks ties by title then ID, never reversed", () => {
    const x2 = item({ channel_id: "2", title: "Same", video_count: 5 });
    const x1 = item({ channel_id: "1", title: "same", video_count: 5 });
    const y = item({ channel_id: "0", title: "Other", video_count: 5 });
    for (const order of ["asc", "desc"] as const)
      expect(
        ids(viewChannels([x2, x1, y], state({ sort: "videos", order }))),
      ).toEqual(["0", "1", "2"]);
  });

  it("puts an unparseable added_at last in both directions", () => {
    const bad = item({ channel_id: "z", title: "Aaa", added_at: "nope" });
    for (const order of ["asc", "desc"] as const)
      expect(
        ids(viewChannels([bad, a, b], state({ sort: "added", order })))[2],
      ).toBe("z");
  });

  it.each([
    ["alp", ["b"]],
    ["  BRAV ", ["a"]],
    ["UC", []],
    ["c", ["c"]],
    ["(", []],
    [".", []],
    ["*", []],
    ["\\", []],
  ])("searches %j", (q, want) => {
    expect(ids(viewChannels(rows, state({ q })))).toEqual(want);
  });

  it("searches the shown title (the ID for a null title) and the ID", () => {
    const id = "UC" + "q".repeat(22);
    const rowsById = [item({ channel_id: id, title: null }), a];
    expect(ids(viewChannels(rowsById, state({ q: "UC" })))).toEqual([id]);
    expect(ids(viewChannels(rowsById, state({ q: "qqq" })))).toEqual([id]);
  });

  it("treats regular-expression characters as plain text", () => {
    const re = item({ channel_id: "r", title: "C++ (a.b) *" });
    expect(ids(viewChannels([re, a], state({ q: "(a.b) *" })))).toEqual(["r"]);
    expect(ids(viewChannels([re, a], state({ q: "a.c" })))).toEqual([]);
  });

  it("matches non-ASCII text case-insensitively", () => {
    const ru = item({ channel_id: "u", title: "Новости" });
    expect(ids(viewChannels([ru, a], state({ q: "НОВОС" })))).toEqual(["u"]);
  });

  it("filters by followed state alone and with q", () => {
    expect(ids(viewChannels(rows, state({ followed: "yes" })))).toEqual([
      "b",
      "c",
    ]);
    expect(ids(viewChannels(rows, state({ followed: "no" })))).toEqual(["a"]);
    expect(
      ids(viewChannels(rows, state({ followed: "yes", q: "alp" }))),
    ).toEqual(["b"]);
    expect(
      ids(viewChannels(rows, state({ followed: "no", q: "alp" }))),
    ).toEqual([]);
  });
});
