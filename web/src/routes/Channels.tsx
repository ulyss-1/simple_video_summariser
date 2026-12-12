import { useEffect, useRef, useState } from "react";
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

  const go = (patch: Partial<ChannelsState>, replace = false) => {
    // A control change can hide the row that has a confirmation open.
    setOpen(null);
    setParams(toChannelsSearchParams({ ...state, ...patch }), { replace });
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
  onDone,
}: {
  item: ChannelItem;
  open: Confirmation | null;
  onOpen: (kind: Confirmation) => void;
  onClose: () => void;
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

  const busy = unfollow.isPending || del.isPending || follow.isPending;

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
        <p className="channel-row__head">
          <strong>{title}</strong>{" "}
          <span className={item.active ? "badge badge--success" : "badge"}>
            {item.active ? "Following" : "Not followed"}
          </span>
        </p>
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
        {follow.isError && (
          <p className="alert alert--danger" role="alert">
            {registerErrorMessage(follow.error)}
          </p>
        )}
      </div>
    </li>
  );
}
