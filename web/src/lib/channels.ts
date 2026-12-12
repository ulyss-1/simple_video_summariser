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
