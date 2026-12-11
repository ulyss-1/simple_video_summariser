// The two inline confirmation sentences of a channel (#340, #447), shared by the
// catalog page and the Channels page so their text cannot drift (design-system 7.7).

const videos = (count: number) => `${count} video${count === 1 ? "" : "s"}`;

export function unfollowConfirmText(title: string, count: number): string {
  return `Stop following ${title}? Its ${videos(count)} stay in the Library. New uploads are no longer checked, and an unfinished backfill is cancelled.`;
}

export function deleteConfirmText(title: string, count: number): string {
  return count === 0
    ? `Delete ${title}? It has no videos in the Library.`
    : `Delete ${title} and all ${count} of its videos, including videos you added by URL? Their transcripts, summaries and stored audio are permanently removed and any processing is stopped. Following the channel again will not bring these videos back; adding a video by its URL processes it again.`;
}
