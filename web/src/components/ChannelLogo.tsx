import { useState } from "react";
import { parseChannelId } from "../lib/channelCatalog";

/**
 * A channel's stored logo (#446, #447), 48x48. The one `<img>` of the app that
 * comes from our own origin (`/api/channels/{id}/logo`, covered by `img-src 'self'`):
 * the URL is built only from a valid channel ID, and nothing is fetched from
 * anywhere else. No logo, or one that fails to load, is a neutral empty
 * placeholder of the same size (no icon, initial or text).
 */
export function ChannelLogo({
  channelId,
  hasLogo,
}: {
  channelId: string;
  hasLogo: boolean;
}) {
  const [failed, setFailed] = useState(false);
  const id = parseChannelId(channelId);
  if (!hasLogo || failed || id === null)
    return (
      <span className="channel-logo channel-logo--empty" aria-hidden="true" />
    );
  return (
    <img
      className="channel-logo"
      src={`/api/channels/${id}/logo`}
      alt=""
      width={48}
      height={48}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}
