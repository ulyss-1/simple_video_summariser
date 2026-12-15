import { useQuery } from "@tanstack/react-query";
import type { components } from "../api";
import { api, ApiError } from "../api";
import { parseChannelId } from "../lib/channelCatalog";

export type ChannelList = components["schemas"]["ChannelList"];
export type ChannelItem = components["schemas"]["ChannelItem"];

const nullableString = (v: unknown) => v === null || typeof v === "string";
const count = (v: unknown) => typeof v === "number" && Number.isFinite(v);

function isChannelItem(v: unknown): v is ChannelItem {
  if (typeof v !== "object" || v === null) return false;
  const o = v as Record<string, unknown>;
  return (
    typeof o.channel_id === "string" &&
    parseChannelId(o.channel_id) !== null &&
    nullableString(o.title) &&
    nullableString(o.youtube_title) &&
    nullableString(o.custom_title) &&
    typeof o.active === "boolean" &&
    typeof o.added_at === "string" &&
    count(o.video_count) &&
    count(o.decoded_count) &&
    typeof o.has_logo === "boolean" &&
    (o.youtube_video_count === null || count(o.youtube_video_count)) &&
    nullableString(o.youtube_checked_at) &&
    nullableString(o.handle)
  );
}

function isChannelList(v: unknown): v is ChannelList {
  if (typeof v !== "object" || v === null) return false;
  const o = v as Record<string, unknown>;
  return (
    Array.isArray(o.items) &&
    o.items.every(isChannelItem) &&
    typeof o.total === "number"
  );
}

/** Fixed, user-facing text for a channel list that could not be loaded. Nothing from the exception is used. */
export function channelsErrorMessage(error: unknown): string {
  if (
    error instanceof ApiError &&
    error.kind === "http" &&
    error.status === 503
  ) {
    return "The database is unavailable. Try again shortly.";
  }
  return "Could not load the channels.";
}

/** A 4xx will not change on a retry (design-system 7.5), so the page offers no Retry for it. */
export function isChannelsRetryable(error: unknown): boolean {
  if (error instanceof ApiError && error.kind === "http")
    return error.status === undefined || error.status >= 500;
  return true;
}

/**
 * The first page of GET /api/channels (up to the server default of 200, far
 * above the expected tens of channels), for the Channels page and the Library
 * channel picker. A body that is not the expected shape is an error state.
 */
export function useChannels() {
  return useQuery({
    queryKey: ["channels"],
    queryFn: async ({ signal }): Promise<ChannelList> => {
      const body: unknown = await api.get("/channels", { signal });
      if (!isChannelList(body)) throw new Error("Unexpected response shape");
      return body;
    },
  });
}
