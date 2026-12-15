import { useChannels } from "../hooks/useChannels";
import { atChannelCap, MAX_CHANNELS } from "../lib/library";

interface Props {
  /** The ticked channel IDs, in the order the URL holds them. */
  selected: readonly string[];
  /** Called with the ID the reader ticked or unticked; the caller computes the new list. */
  onToggle: (id: string) => void;
  /** Titles of channels seen elsewhere on the page, for IDs the channel list does not know. */
  seenTitles?: ReadonlyMap<string, string>;
  /** Overridable so a test can prove the cap with a small number. */
  maxChannels?: number;
  /** Shown when the list has loaded and is empty (and nothing is ticked). Omitted: nothing. */
  emptyText?: string;
}

// The Channels fieldset shared by the Library's Filter panel and the Search
// channel picker: loading and error lines, the scrolling checkbox list with the
// IDs the list does not know first (so they can be unticked), and the cap line.
// It holds no state: the ticked set is the caller's (the URL).
export function ChannelCheckboxes({
  selected,
  onToggle,
  seenTitles,
  maxChannels = MAX_CHANNELS,
  emptyText,
}: Props) {
  const channels = useChannels();
  const listed = channels.data?.items ?? [];
  const listedIds = new Set(listed.map((c) => c.channel_id));
  const unlisted = channels.isPending
    ? []
    : selected.filter((id) => !listedIds.has(id));
  const nameOf = (id: string): string =>
    listed.find((c) => c.channel_id === id)?.title ?? seenTitles?.get(id) ?? id;
  const capped = atChannelCap(selected, maxChannels);
  const empty =
    emptyText !== undefined &&
    channels.data !== undefined &&
    listed.length === 0 &&
    unlisted.length === 0;

  return (
    <fieldset className="filter-group">
      <legend>Channels</legend>
      {channels.isPending && (
        <p className="muted" role="status">
          Loading channels…
        </p>
      )}
      {channels.isError && (
        <p className="alert alert--danger" role="alert">
          Could not load channels
        </p>
      )}
      {empty && <p className="muted">{emptyText}</p>}
      <ul className="filter-options filter-options--scroll">
        {[...unlisted, ...listed.map((c) => c.channel_id)].map((id) => (
          <li key={id}>
            <label className="filter-option">
              <input
                type="checkbox"
                checked={selected.includes(id)}
                disabled={capped && !selected.includes(id)}
                onChange={() => onToggle(id)}
              />
              <span>{nameOf(id)}</span>
            </label>
          </li>
        ))}
      </ul>
      {capped && <p className="muted">At most {maxChannels} channels</p>}
    </fieldset>
  );
}
