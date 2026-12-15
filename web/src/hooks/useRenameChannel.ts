import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type components } from "../api";

export type RenamedChannel = components["schemas"]["ChannelDetailOut"];

/** The length cap the API enforces (`MAX_CHANNEL_NAME_CHARS`, #449); the input's `maxLength`. */
export const MAX_CHANNEL_NAME_CHARS = 100;

/**
 * Every query that can show a channel name (#449): the channel list and detail, the Library,
 * the video page, search results, Recently deleted and Ops.
 */
export const CHANNEL_NAME_QUERY_KEYS = [
  "channels",
  "channel",
  "videos",
  "video",
  "search",
  "deleted-videos",
  "ops",
] as const;

/** Fixed, user-facing text for a failed rename. Nothing from the response or the exception is used. */
export function renameErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.kind === "http") {
    switch (error.status) {
      case 422:
        return "The name is invalid.";
      case 404:
        return "This channel no longer exists.";
      case 503:
        return "The database is unavailable. Try again shortly.";
    }
  }
  return "Could not save the name.";
}

const nullableString = (v: unknown) => v === null || typeof v === "string";

function isRenamedChannel(v: unknown): v is RenamedChannel {
  if (typeof v !== "object" || v === null) return false;
  const o = v as Record<string, unknown>;
  return (
    typeof o.channel_id === "string" &&
    nullableString(o.title) &&
    nullableString(o.youtube_title) &&
    nullableString(o.custom_title) &&
    nullableString(o.handle)
  );
}

/**
 * PATCH /api/channels/{id} (#449) with `{custom_title}`: a string names the channel, `null` resets
 * it to the YouTube title. Never retried automatically. On success every query that shows a
 * channel name is refetched, and the mutation settles only after that, so the caller's
 * `onSuccess` runs with the new name already on screen.
 */
export function useRenameChannel(channelId: string) {
  const client = useQueryClient();
  return useMutation({
    retry: 0,
    mutationFn: async (customTitle: string | null): Promise<RenamedChannel> => {
      const body: unknown = await api.patch("/channels/{channel_id}", {
        params: { path: { channel_id: channelId } },
        body: { custom_title: customTitle },
      });
      if (!isRenamedChannel(body)) throw new Error("Unexpected response shape");
      return body;
    },
    onSuccess: () =>
      Promise.all(
        CHANNEL_NAME_QUERY_KEYS.map((key) =>
          client.invalidateQueries({ queryKey: [key] }),
        ),
      ),
    onError: (error) => {
      if (
        error instanceof ApiError &&
        error.kind === "http" &&
        error.status === 404
      ) {
        void client.invalidateQueries({ queryKey: ["channels"] });
      }
    },
  });
}
