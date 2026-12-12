import {
  CHANNEL_SORTS,
  MAX_CHANNEL_QUERY,
  defaultOrder,
  hasChannelFilters,
  type ChannelFollowed,
  type ChannelOrder,
  type ChannelSort,
  type ChannelsState,
} from "../lib/channels";

interface Props {
  state: ChannelsState;
  /** Every control writes the URL through this one callback. */
  onChange: (patch: Partial<ChannelsState>, replace?: boolean) => void;
  onClearAll: () => void;
}

const SORT_LABEL: Record<ChannelSort, string> = {
  title: "Title",
  added: "Date added",
  videos: "Videos in the Library",
  decoded: "Decoded",
};

// The Channels page toolbar (#448): search, followed state, sort key and order.
// It holds no state of its own: each control shows what the URL holds.
export function ChannelFilters({ state, onChange, onClearAll }: Props) {
  return (
    <form className="card filters" onSubmit={(e) => e.preventDefault()}>
      <label className="field">
        Search channels{" "}
        <input
          className="input"
          type="search"
          maxLength={MAX_CHANNEL_QUERY}
          value={state.q ?? ""}
          onChange={(e) =>
            // Typing replaces the history entry; a blank box removes `q`.
            onChange(
              { q: e.target.value.trim() === "" ? null : e.target.value },
              true,
            )
          }
        />
      </label>
      <label className="field">
        Show{" "}
        <select
          className="input"
          value={state.followed ?? ""}
          onChange={(e) =>
            onChange({
              followed: (e.target.value || null) as ChannelFollowed | null,
            })
          }
        >
          <option value="">All channels</option>
          <option value="yes">Following</option>
          <option value="no">Not followed</option>
        </select>
      </label>
      <label className="field">
        Sort by{" "}
        <select
          className="input"
          value={state.sort ?? ""}
          onChange={(e) => {
            const sort = (e.target.value || null) as ChannelSort | null;
            onChange({ sort, order: defaultOrder(sort) });
          }}
        >
          <option value="">Followed first</option>
          {CHANNEL_SORTS.map((s) => (
            <option key={s} value={s}>
              {SORT_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      {state.sort !== null && (
        <label className="field">
          Order{" "}
          <select
            className="input"
            value={state.order}
            onChange={(e) =>
              onChange({ order: e.target.value as ChannelOrder })
            }
          >
            <option value="asc">Ascending</option>
            <option value="desc">Descending</option>
          </select>
        </label>
      )}
      {hasChannelFilters(state) && (
        <button className="btn" type="button" onClick={onClearAll}>
          Clear all filters
        </button>
      )}
    </form>
  );
}
