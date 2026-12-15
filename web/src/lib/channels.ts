// Pure helpers for the Channels page (#447): order, display title and the two
// muted lines of a row. No React, no network.
import type { ChannelItem } from "../hooks/useChannels";
import { publishedDate } from "./library";
import { formatCount } from "./transcript";

/** The title, or the channel ID when there is none (as the catalog page does). */
export function channelTitle(
  item: Pick<ChannelItem, "title" | "channel_id">,
): string {
  return item.title === null || item.title === ""
    ? item.channel_id
    : item.title;
}

/** Followed channels first, then the unfollowed; each group keeps the API's order. */
export function orderChannels(items: readonly ChannelItem[]): ChannelItem[] {
  return [...items.filter((c) => c.active), ...items.filter((c) => !c.active)];
}

export const CHANNEL_SORTS = ["title", "added", "videos", "decoded"] as const;
export type ChannelSort = (typeof CHANNEL_SORTS)[number];
export type ChannelOrder = "asc" | "desc";
export type ChannelFollowed = "yes" | "no";

/** The longest search text the page accepts (#448). */
export const MAX_CHANNEL_QUERY = 100;

/** What the URL holds for the Channels page (#448). `sort: null` is "Followed first". */
export interface ChannelsState {
  /** The search text as typed (not trimmed), or null. */
  q: string | null;
  followed: ChannelFollowed | null;
  sort: ChannelSort | null;
  /** Meaningful only with a `sort`; the key's default direction otherwise. */
  order: ChannelOrder;
}

export type ChannelsKey = "q" | "followed" | "sort" | "order";

export interface ParsedChannelsParams {
  state: ChannelsState;
  /** Keys whose value was bad; the page drops them from the URL. */
  invalid: ChannelsKey[];
}

/** The direction a sort key starts in: names ascend, dates and counts descend. */
export function defaultOrder(sort: ChannelSort | null): ChannelOrder {
  return sort === null || sort === "title" ? "asc" : "desc";
}

export const EMPTY_CHANNELS_STATE: ChannelsState = {
  q: null,
  followed: null,
  sort: null,
  order: "asc",
};

/** A search text or a followed filter is set (sorting is not a filter). */
export function hasChannelFilters(state: ChannelsState): boolean {
  return state.q !== null || state.followed !== null;
}

/** Validate the four known keys; unknown ones are ignored, never forwarded. */
export function parseChannelsParams(
  params: URLSearchParams,
  maxQuery: number = MAX_CHANNEL_QUERY,
): ParsedChannelsParams {
  const invalid: ChannelsKey[] = [];

  const read = (
    key: ChannelsKey,
    ok: (v: string) => boolean,
  ): string | null => {
    const all = params.getAll(key);
    if (all.length === 0) return null;
    const v = all[0] as string;
    if (all.length > 1 || !ok(v)) {
      invalid.push(key);
      return null;
    }
    return v;
  };

  const q = read("q", (v) => v.trim() !== "" && v.length <= maxQuery);
  const followed = read("followed", (v) => v === "yes" || v === "no");
  const sort = read("sort", (v) =>
    (CHANNEL_SORTS as readonly string[]).includes(v),
  ) as ChannelSort | null;
  const order = read("order", (v) => v === "asc" || v === "desc");
  // `order` means nothing without a valid `sort`: a bad sort drops it too.
  if (sort === null && order !== null) invalid.push("order");
  return {
    state: {
      q,
      followed: followed as ChannelFollowed | null,
      sort,
      order:
        sort === null ? "asc" : ((order ?? defaultOrder(sort)) as ChannelOrder),
    },
    invalid,
  };
}

/** The URL form of a state: defaults are omitted, so the default view has no query. */
export function toChannelsSearchParams(state: ChannelsState): URLSearchParams {
  const p = new URLSearchParams();
  if (state.q !== null) p.set("q", state.q);
  if (state.followed !== null) p.set("followed", state.followed);
  if (state.sort !== null) {
    p.set("sort", state.sort);
    if (state.order !== defaultOrder(state.sort)) p.set("order", state.order);
  }
  return p;
}

const lower = (item: ChannelItem) => channelTitle(item).toLowerCase();

// UTF-16 code units, like the Library's COLLATE "C"; never locale-dependent.
function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

// Equal keys: title ascending, then ID ascending, whichever way the list runs.
function compareTie(a: ChannelItem, b: ChannelItem): number {
  return (
    compareText(lower(a), lower(b)) || compareText(a.channel_id, b.channel_id)
  );
}

/** The channels the page shows: searched, filtered by followed state, then sorted. */
export function viewChannels(
  items: readonly ChannelItem[],
  state: ChannelsState,
): ChannelItem[] {
  const needle = state.q === null ? "" : state.q.trim().toLowerCase();
  const kept = items.filter((c) => {
    if (state.followed === "yes" && !c.active) return false;
    if (state.followed === "no" && c.active) return false;
    return (
      needle === "" ||
      lower(c).includes(needle) ||
      c.channel_id.toLowerCase().includes(needle) ||
      (c.handle !== null && c.handle.toLowerCase().includes(needle))
    );
  });
  const { sort } = state;
  if (sort === null) return orderChannels(kept);
  const sign = state.order === "asc" ? 1 : -1;
  const key = (c: ChannelItem): number | string =>
    sort === "title"
      ? lower(c)
      : sort === "added"
        ? Date.parse(c.added_at)
        : sort === "videos"
          ? c.video_count
          : c.decoded_count;
  return [...kept].sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    if (typeof ka === "number" && typeof kb === "number") {
      // An unparseable date is last whichever way the list runs.
      const na = Number.isNaN(ka);
      const nb = Number.isNaN(kb);
      if (na || nb) return na && nb ? compareTie(a, b) : na ? 1 : -1;
      if (ka !== kb) return (ka < kb ? -1 : 1) * sign;
    } else if (typeof ka === "string" && typeof kb === "string") {
      if (ka !== kb) return compareText(ka, kb) * sign;
    }
    return compareTie(a, b);
  });
}

/** `Added 2026-09-01 · 3 videos in the Library · decoded 2` */
export function addedLine(item: ChannelItem): string {
  const date = publishedDate(item.added_at) ?? "Date unknown";
  const n = item.video_count;
  return `Added ${date} · ${formatCount(n)} video${n === 1 ? "" : "s"} in the Library · decoded ${formatCount(item.decoded_count)}`;
}

/** `42 on YouTube, checked 2026-09-02`, or "not checked yet" when either value is missing. */
export function youtubeLine(item: ChannelItem): string {
  const checked = publishedDate(item.youtube_checked_at);
  if (item.youtube_video_count === null || checked === null)
    return "not checked yet";
  return `${formatCount(item.youtube_video_count)} on YouTube, checked ${checked}`;
}
