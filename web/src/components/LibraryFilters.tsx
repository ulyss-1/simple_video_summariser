import { Link } from "react-router";
import { useDisclosure } from "../hooks/useDisclosure";
import { useChannels } from "../hooks/useChannels";
import { ChannelCheckboxes } from "./ChannelCheckboxes";
import { searchChannelHref } from "../lib/search";
import {
  hasFilters,
  isValidDate,
  MAX_CHANNELS,
  statusFilterLabel,
  STATUSES,
  tickedCount,
  toggleChannel,
  toggleStatus,
  type LibraryState,
} from "../lib/library";

interface Props {
  state: LibraryState;
  /** Titles of channels seen in the rows on screen, for IDs the channel list does not know. */
  seenTitles: ReadonlyMap<string, string>;
  onChange: (patch: Partial<LibraryState>) => void;
  onClearAll: () => void;
  /** Overridable so a test can prove the cap with a small number. */
  maxChannels?: number;
}

// The Library's filter toolbar (#452): From, To, the Filter disclosure with its
// inline panel of channel and status checkboxes, and the active-filter summary.
// Every change goes through `onChange`, which writes the URL; the only local
// state is whether the panel is open.
export function LibraryFilters({
  state,
  seenTitles,
  onChange,
  onClearAll,
  maxChannels = MAX_CHANNELS,
}: Props) {
  const { open, buttonProps, panelProps } = useDisclosure();
  const channels = useChannels();

  const listed = channels.data?.items ?? [];
  const nameOf = (id: string): string =>
    listed.find((c) => c.channel_id === id)?.title ?? seenTitles.get(id) ?? id;
  const count = tickedCount(state);
  const onDate = (key: "from" | "to", value: string) => {
    if (value === "") onChange({ [key]: null });
    else if (isValidDate(value)) onChange({ [key]: value });
  };

  return (
    <>
      <form className="card filters" onSubmit={(e) => e.preventDefault()}>
        <label className="field">
          From{" "}
          <input
            className="input"
            type="date"
            value={state.from ?? ""}
            onChange={(e) => onDate("from", e.target.value)}
          />
        </label>
        <label className="field">
          To{" "}
          <input
            className="input"
            type="date"
            value={state.to ?? ""}
            onChange={(e) => onDate("to", e.target.value)}
          />
        </label>
        <button className="btn" type="button" {...buttonProps}>
          {count === 0 ? "Filter" : `Filter (${count})`}
        </button>
        {hasFilters(state) && (
          <button className="btn" type="button" onClick={onClearAll}>
            Clear all filters
          </button>
        )}
      </form>

      <div
        className="card filter-panel"
        role="group"
        aria-label="Filter videos"
        {...panelProps}
      >
        <ChannelCheckboxes
          selected={state.channels}
          onToggle={(id) =>
            onChange({
              channels: toggleChannel(state.channels, id, maxChannels),
            })
          }
          seenTitles={seenTitles}
          maxChannels={maxChannels}
        />
        <fieldset className="filter-group">
          <legend>Status</legend>
          <ul className="filter-options">
            {STATUSES.map((s) => (
              <li key={s}>
                <label className="filter-option">
                  <input
                    type="checkbox"
                    checked={state.statuses.includes(s)}
                    onChange={() =>
                      onChange({ statuses: toggleStatus(state.statuses, s) })
                    }
                  />
                  <span>{statusFilterLabel(s)}</span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
        {count > 0 && (
          <div>
            <button
              className="btn"
              type="button"
              onClick={() => onChange({ channels: [], statuses: [] })}
            >
              Clear channels and statuses
            </button>
          </div>
        )}
      </div>

      {!open && count > 0 && (
        <div className="row" role="group" aria-label="Active filters">
          {state.channels.length > 0 && (
            <span className="row">
              <span>
                Channels:{" "}
                <strong>{state.channels.map(nameOf).join(", ")}</strong>
              </span>
              <button
                className="btn"
                type="button"
                onClick={() => onChange({ channels: [] })}
              >
                Clear channels
              </button>
            </span>
          )}
          {state.statuses.length > 0 && (
            <span className="row">
              <span>
                Status:{" "}
                <strong>
                  {state.statuses.map(statusFilterLabel).join(", ")}
                </strong>
              </span>
              <button
                className="btn"
                type="button"
                onClick={() => onChange({ statuses: [] })}
              >
                Clear status
              </button>
            </span>
          )}
          {state.channels.length === 1 && (
            <Link
              className="link-target"
              to={`/channels/${state.channels[0]}/catalog`}
            >
              Manage channel
            </Link>
          )}
          {state.channels.length > 0 && (
            <Link className="link-target" to={searchChannelHref(state.channels)}>
              {state.channels.length === 1
                ? "Search this channel"
                : "Search these channels"}
            </Link>
          )}
        </div>
      )}
    </>
  );
}
