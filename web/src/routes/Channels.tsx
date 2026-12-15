import { useEffect, useId, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { ChannelFilters } from "../components/ChannelFilters";
import { ChannelLogo } from "../components/ChannelLogo";
import {
  channelsErrorMessage,
  isChannelsRetryable,
  useChannels,
  type ChannelItem,
} from "../hooks/useChannels";
import {
  deleteChannelErrorMessage,
  channelDeletedNotice,
  useDeleteChannel,
} from "../hooks/useDeleteChannel";
import { useRegisterChannel } from "../hooks/useRegisterChannel";
import {
  MAX_CHANNEL_NAME_CHARS,
  renameErrorMessage,
  useRenameChannel,
  type RenamedChannel,
} from "../hooks/useRenameChannel";
import {
  unfollowErrorMessage,
  useUnfollowChannel,
} from "../hooks/useUnfollowChannel";
import { registerErrorMessage } from "../lib/channelCatalog";
import { deleteConfirmText, unfollowConfirmText } from "../lib/channelConfirm";
import {
  addedLine,
  channelTitle,
  hasChannelFilters,
  parseChannelsParams,
  toChannelsSearchParams,
  viewChannels,
  youtubeLine,
  type ChannelsState,
} from "../lib/channels";

import { searchChannelHref } from "../lib/search";

type Confirmation = "unfollow" | "delete";

interface OpenConfirmation {
  channelId: string;
  kind: Confirmation;
}

// Every channel in the library, followed or not, with its actions (#447).
// TanStack Query owns the list and the mutations; the one open confirmation and
// the status line are local to this route. Everything the API sends renders as a
// React text child, never as HTML.
export function Channels() {
  const channels = useChannels();
  const [params, setParams] = useSearchParams();
  const { state, invalid } = parseChannelsParams(params);
  const [open, setOpen] = useState<OpenConfirmation | null>(null);
  // The one row whose name is being edited (#449); opening another drops the first draft.
  const [editing, setEditing] = useState<string | null>(null);
  // A fresh object per message, so the same text twice still moves focus again.
  const [status, setStatus] = useState<{ text: string } | null>(null);
  const statusRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (status !== null) statusRef.current?.focus();
  }, [status]);

  // A bad parameter is dropped from the URL (replace, not push). This render
  // already ignores it, so the list never empties because of one.
  const invalidKeys = invalid.join(",");
  useEffect(() => {
    if (invalidKeys === "") return;
    const next = new URLSearchParams(params);
    for (const key of invalidKeys.split(",")) next.delete(key);
    setParams(next, { replace: true });
  }, [invalidKeys, params, setParams]);

  // The URL moves before React renders it: the router applies a navigation in a
  // transition, so a control changed again in that gap would start from a stale
  // `state` and undo the first change (typing "Ti" in Sort by, a Tab to Order that
  // lands before the control exists). `written` holds what the controls wrote and
  // that this render has not shown yet; the next change starts from its newest entry.
  const written = useRef<{ keys: string[]; state: ChannelsState } | null>(null);
  const shown = params.toString();
  useEffect(() => {
    const pending = written.current;
    if (pending === null) return;
    // Caught up with the last write, or the URL went somewhere else (Back): drop it.
    if (!pending.keys.includes(shown) || pending.keys.at(-1) === shown)
      written.current = null;
  }, [shown]);

  const go = (patch: Partial<ChannelsState>, replace = false) => {
    // A control change can hide the row that has a confirmation open.
    setOpen(null);
    const next = { ...(written.current?.state ?? state), ...patch };
    const search = toChannelsSearchParams(next);
    written.current = {
      keys: [...(written.current?.keys ?? []), search.toString()],
      state: next,
    };
    setParams(search, { replace, preventScrollReset: true });
  };
  const clearAll = () => go({ q: null, followed: null });

  const loaded = channels.data?.items ?? [];
  const items = viewChannels(loaded, state);
  const filtered = hasChannelFilters(state);
  const total = channels.data?.total ?? 0;
  const empty = channels.data !== undefined && loaded.length === 0;

  const addLink = (
    <Link to="/channels/add" className="btn btn--primary">
      Add channel
    </Link>
  );

  return (
    <section className="page">
      <div className="channels__head">
        <h1>Channels</h1>
        {!empty && addLink}
      </div>

      <p
        ref={statusRef}
        tabIndex={-1}
        aria-live="polite"
        className="channels__status"
      >
        {status?.text}
      </p>

      {channels.isPending && <p role="status">Loading channels…</p>}

      {channels.isError && (
        <div className="alert alert--danger" role="alert">
          <p>{channelsErrorMessage(channels.error)}</p>
          {isChannelsRetryable(channels.error) && (
            <button
              className="btn"
              type="button"
              onClick={() => void channels.refetch()}
            >
              Retry
            </button>
          )}
        </div>
      )}

      {empty && (
        <>
          <p>No channels yet</p>
          <p>{addLink}</p>
        </>
      )}

      {loaded.length > 0 && (
        <>
          <ChannelFilters state={state} onChange={go} onClearAll={clearAll} />
          {filtered && (
            <p role="status" className="muted">
              {`${items.length} of ${loaded.length} channels match`}
            </p>
          )}
          {total > loaded.length && (
            <p className="muted">{`Showing ${loaded.length} of ${total} channels`}</p>
          )}
          {items.length === 0 ? (
            <>
              <p>No channels match these filters</p>
              <p>
                <button className="btn" type="button" onClick={clearAll}>
                  Clear all filters
                </button>
              </p>
            </>
          ) : (
            <ul className="channel-list" aria-label="Channels">
              {items.map((item) => (
                <ChannelRow
                  key={item.channel_id}
                  item={item}
                  open={open?.channelId === item.channel_id ? open.kind : null}
                  onOpen={(kind) =>
                    setOpen({ channelId: item.channel_id, kind })
                  }
                  onClose={() => setOpen(null)}
                  editing={editing === item.channel_id}
                  onEdit={() => setEditing(item.channel_id)}
                  onEditClose={() => setEditing(null)}
                  onDone={(text) => {
                    setOpen(null);
                    setStatus({ text });
                  }}
                />
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function ChannelRow({
  item,
  open,
  onOpen,
  onClose,
  editing,
  onEdit,
  onEditClose,
  onDone,
}: {
  item: ChannelItem;
  open: Confirmation | null;
  onOpen: (kind: Confirmation) => void;
  onClose: () => void;
  editing: boolean;
  onEdit: () => void;
  onEditClose: () => void;
  onDone: (text: string) => void;
}) {
  const channelId = item.channel_id;
  const title = channelTitle(item);
  const count = item.video_count;
  const unfollow = useUnfollowChannel(channelId);
  const del = useDeleteChannel(channelId, (deletedVideos) =>
    onDone(channelDeletedNotice(deletedVideos)),
  );
  const follow = useRegisterChannel();
  const rename = useRenameChannel(channelId);
  const renameSentRef = useRef(false);
  const editRef = useRef<HTMLButtonElement>(null);
  const restoreEditRef = useRef(false);

  // Set synchronously on click: isPending only turns true on a later render.
  const sentRef = useRef(false);
  const unfollowRef = useRef<HTMLButtonElement>(null);
  const deleteRef = useRef<HTMLButtonElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const restoreRef = useRef<Confirmation | null>(null);

  useEffect(() => {
    if (open === "unfollow") keepRef.current?.focus();
    else if (open === "delete") cancelRef.current?.focus();
    else if (restoreRef.current !== null) {
      const target =
        restoreRef.current === "unfollow" ? unfollowRef : deleteRef;
      restoreRef.current = null;
      target.current?.focus();
    }
  }, [open]);

  // Cancel returns focus to "Edit name"; a save moves it to the status line instead.
  useEffect(() => {
    if (!editing && restoreEditRef.current) {
      restoreEditRef.current = false;
      editRef.current?.focus();
    }
  }, [editing]);

  const busy =
    unfollow.isPending || del.isPending || follow.isPending || rename.isPending;

  const openConfirm = (kind: Confirmation) => {
    unfollow.reset();
    del.reset();
    sentRef.current = false;
    onOpen(kind);
  };

  const close = () => {
    restoreRef.current = open;
    onClose();
  };

  const confirmUnfollow = () => {
    if (sentRef.current) return;
    sentRef.current = true;
    unfollow.mutate(undefined, {
      onSuccess: (response) =>
        onDone(
          `Channel unfollowed${response.backfill === null ? "" : " · Backfill cancelled"}`,
        ),
      // Latched after a success (the channel is no longer followed); only a failure re-arms it.
      onError: () => {
        sentRef.current = false;
      },
    });
  };

  const confirmDelete = () => {
    if (sentRef.current) return;
    sentRef.current = true;
    del.mutate(undefined, {
      // Latched after a success: the row is about to leave the list.
      onError: () => {
        sentRef.current = false;
      },
    });
  };

  const openEdit = () => {
    rename.reset();
    renameSentRef.current = false;
    onEdit();
  };

  const cancelEdit = () => {
    restoreEditRef.current = true;
    rename.reset();
    onEditClose();
  };

  // `null` resets the name. An unchanged name closes the form with no request.
  const saveName = (name: string | null) => {
    if (renameSentRef.current) return;
    if (editing && name === item.custom_title) {
      cancelEdit();
      return;
    }
    renameSentRef.current = true;
    rename.mutate(name, {
      onSuccess: (renamed) => {
        onEditClose();
        onDone(renamedNotice(renamed));
      },
      onSettled: () => {
        renameSentRef.current = false;
      },
    });
  };

  const startFollow = () => {
    if (sentRef.current) return;
    sentRef.current = true;
    follow.reset();
    follow.mutate(
      { url: channelId },
      {
        onSuccess: () => onDone(`Following ${title} from now on`),
        onSettled: () => {
          sentRef.current = false;
        },
      },
    );
  };

  return (
    <li className="card channel-row">
      <ChannelLogo channelId={channelId} hasLogo={item.has_logo} />
      <div className="channel-row__body">
        <div className="channel-row__head">
          {editing ? (
            <RenameForm
              item={item}
              pending={rename.isPending}
              onSave={saveName}
              onCancel={cancelEdit}
            />
          ) : (
            <>
              <strong>{title}</strong>{" "}
              <span className={item.active ? "badge badge--success" : "badge"}>
                {item.active ? "Following" : "Not followed"}
              </span>
            </>
          )}
        </div>
        {item.handle !== null && <p className="muted">{item.handle}</p>}
        {item.custom_title !== null && item.youtube_title !== null && (
          <p className="muted">{`YouTube title: ${item.youtube_title}`}</p>
        )}
        <p className="muted">{addedLine(item)}</p>
        <p className="muted">{youtubeLine(item)}</p>
        <div className="row">
          <Link
            className="btn"
            to={`/channels/${channelId}/catalog`}
            aria-label={`Open ${title}`}
          >
            Open
          </Link>
          <Link
            className="btn"
            to={searchChannelHref([channelId])}
            aria-label={`Search this channel: ${title}`}
          >
            Search this channel
          </Link>
          {item.active ? (
            <button
              ref={unfollowRef}
              className="btn"
              type="button"
              aria-label={`Unfollow ${title}`}
              disabled={busy || open === "unfollow"}
              onClick={() => openConfirm("unfollow")}
            >
              Unfollow
            </button>
          ) : (
            <button
              className="btn"
              type="button"
              aria-label={`Follow ${title}`}
              disabled={busy}
              onClick={startFollow}
            >
              {follow.isPending ? "Following…" : "Follow"}
            </button>
          )}
          <button
            ref={editRef}
            className="btn"
            type="button"
            aria-label={`Edit name of ${title}`}
            disabled={busy || editing}
            onClick={openEdit}
          >
            Edit name
          </button>
          {item.custom_title !== null && (
            <button
              className="btn"
              type="button"
              aria-label={`Reset name of ${title}`}
              disabled={busy}
              onClick={() => saveName(null)}
            >
              Reset name
            </button>
          )}
          <button
            ref={deleteRef}
            className="btn"
            type="button"
            aria-label={`Delete ${title}`}
            disabled={busy || open === "delete"}
            onClick={() => openConfirm("delete")}
          >
            Delete
          </button>
        </div>
        {open !== null && (
          <div
            className="row"
            onKeyDown={(e) => {
              if (e.key === "Escape" && !busy) close();
            }}
          >
            {open === "unfollow" ? (
              <>
                <p>{unfollowConfirmText(title, count)}</p>
                <button
                  className="btn btn--primary"
                  type="button"
                  disabled={busy}
                  onClick={confirmUnfollow}
                >
                  Confirm unfollow
                </button>
                <button
                  ref={keepRef}
                  className="btn"
                  type="button"
                  disabled={busy}
                  onClick={close}
                >
                  Keep following
                </button>
              </>
            ) : (
              <>
                <p>{deleteConfirmText(title, count)}</p>
                <button
                  className="btn btn--primary"
                  type="button"
                  disabled={busy || del.isSuccess}
                  onClick={confirmDelete}
                >
                  Confirm delete
                </button>
                <button
                  ref={cancelRef}
                  className="btn"
                  type="button"
                  disabled={busy}
                  onClick={close}
                >
                  Cancel
                </button>
              </>
            )}
          </div>
        )}
        {open === "unfollow" && unfollow.isError && (
          <p className="alert alert--danger" role="alert">
            {unfollowErrorMessage(unfollow.error)}
          </p>
        )}
        {open === "delete" && del.isError && (
          <p className="alert alert--danger" role="alert">
            {deleteChannelErrorMessage(del.error)}
          </p>
        )}
        {rename.isError && (
          <p className="alert alert--danger" role="alert">
            {renameErrorMessage(rename.error)}
          </p>
        )}
        {follow.isError && (
          <p className="alert alert--danger" role="alert">
            {registerErrorMessage(follow.error)}
          </p>
        )}
      </div>
    </li>
  );
}

/** The status line after a rename or a reset (#449), from the API's answer. */
function renamedNotice(renamed: RenamedChannel): string {
  if (renamed.custom_title !== null)
    return `Renamed to ${renamed.custom_title}`;
  return renamed.youtube_title === null
    ? "Name reset"
    : `Name reset to ${renamed.youtube_title}`;
}

// The inline edit of a channel's own name (#449). The draft lives here, so closing the
// form discards it. Enter saves, Escape cancels, and nothing is sent while a save runs.
function RenameForm({
  item,
  pending,
  onSave,
  onCancel,
}: {
  item: ChannelItem;
  pending: boolean;
  onSave: (name: string | null) => void;
  onCancel: () => void;
}) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState(item.custom_title ?? "");

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  return (
    <form
      className="filters"
      onSubmit={(e) => {
        e.preventDefault();
        if (pending) return;
        const trimmed = draft.trim();
        onSave(trimmed === "" ? null : trimmed);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !pending) onCancel();
      }}
    >
      <div className="field">
        <label htmlFor={inputId}>Channel name</label>
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          className="input"
          autoComplete="off"
          maxLength={MAX_CHANNEL_NAME_CHARS}
          placeholder={item.youtube_title ?? item.channel_id}
          value={draft}
          disabled={pending}
          onChange={(e) => setDraft(e.target.value)}
        />
      </div>
      <button type="submit" className="btn btn--primary" disabled={pending}>
        Save
      </button>
      <button
        type="button"
        className="btn"
        disabled={pending}
        onClick={onCancel}
      >
        Cancel
      </button>
    </form>
  );
}
