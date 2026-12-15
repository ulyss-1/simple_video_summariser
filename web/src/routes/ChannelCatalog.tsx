import { useEffect, useId, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import {
  channelDetailErrorMessage,
  isChannelNotFound,
  useChannelDetail,
  type ChannelDetail,
} from '../hooks/useChannelDetail'
import { channelDeletedNotice, deleteChannelErrorMessage, useDeleteChannel } from '../hooks/useDeleteChannel'
import { unfollowErrorMessage, useUnfollowChannel } from '../hooks/useUnfollowChannel'
import {
  useChannelCatalog,
  useDiscoverCatalog,
  useProcessCatalogSelection,
  useRetryCatalogMetadata,
} from '../hooks/useChannelCatalog'
import {
  canonicalVideoUrl,
  catalogErrorMessage,
  CATALOG_RANGES,
  DEFAULT_CATALOG_LIMIT,
  formatCatalogDate,
  knownLabel,
  parseChannelId,
  processButtonLabel,
  processErrorMessage,
  retryMetadataErrorMessage,
  type BulkCatalogResponse,
  type BulkCatalogResult,
  type CatalogItem,
  type CatalogLimit,
} from '../lib/channelCatalog'
import { deleteConfirmText, unfollowConfirmText } from '../lib/channelConfirm'
import { publishedDate } from '../lib/library'
import { searchChannelHref } from '../lib/search'
import { toggleInSet } from '../lib/selection'
import { NARROW_LAYOUT_QUERY, useMediaQuery } from '../lib/useMediaQuery'
import { CatalogCard, CatalogCards } from '../components/CatalogCard'

/** Longer descriptions are cut to this many characters until the reader expands them. */
const DESCRIPTION_PREVIEW_CHARS = 240

// Browse a registered channel's uploads and queue a hand-picked subset (#242).
// TanStack Query owns the catalog and the mutations; the selected ids are local
// to this route (architecture §9). Everything the API sends renders as a React
// text child, never as HTML.
export function ChannelCatalog() {
  const { channelId: raw } = useParams()
  const channelId = parseChannelId(raw)
  if (channelId === null) return <ChannelNotFound />
  return <CatalogView key={channelId} channelId={channelId} />
}

function ChannelNotFound() {
  return (
    <section className="page">
      <h1>Channel not found</h1>
      <p>
        <Link to="/channels/add">Add a channel</Link> · <Link to="/">Back to Library</Link>
      </p>
    </section>
  )
}

function CatalogView({ channelId }: { channelId: string }) {
  const discover = useDiscoverCatalog(channelId)
  const retryMetadata = useRetryCatalogMetadata(channelId)
  const processSelection = useProcessCatalogSelection(channelId)

  const [shownLimit, setShownLimit] = useState<CatalogLimit | null>(null)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [confirming, setConfirming] = useState(false)
  const [results, setResults] = useState<BulkCatalogResponse | null>(null)
  // Expanded descriptions live here, above the layout switch, so crossing 640 px keeps them (#466).
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  // A table from 640 px up, stacked cards below; no matchMedia means the table.
  const wide = useMediaQuery(NARROW_LAYOUT_QUERY, true)

  const catalog = useChannelCatalog(channelId, shownLimit)
  const channel = useChannelDetail(channelId)

  const startedRef = useRef(false)
  const sentRef = useRef(false)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const actionRef = useRef<HTMLButtonElement>(null)
  const returnFocusRef = useRef(false)

  // Discover once on arrival, at the default range. The ref also keeps a
  // development double effect from listing twice.
  useEffect(() => {
    if (startedRef.current) return
    startedRef.current = true
    discover.mutate(DEFAULT_CATALOG_LIMIT, {
      onSuccess: (page) => {
        setShownLimit(page.limit)
      },
    })
  }, [discover])

  useEffect(() => {
    if (confirming) confirmRef.current?.focus()
    else if (returnFocusRef.current) {
      returnFocusRef.current = false
      actionRef.current?.focus()
    }
  }, [confirming])

  const loadRange = (limit: CatalogLimit) => {
    discover.mutate(limit, {
      onSuccess: (page) => {
        setShownLimit(page.limit)
        // Keep a selected id only while it is still a new row of the loaded range.
        const keep = new Set(page.items.filter((item) => !item.known).map((item) => item.video_id))
        setSelected((current) => new Set([...current].filter((id) => keep.has(id))))
      },
    })
  }

  const items = catalog.data?.items ?? []
  const selectedIds = items
    .filter((item) => !item.known && selected.has(item.video_id))
    .map((item) => item.video_id)
  const busy = discover.isPending || processSelection.isPending
  const requested = discover.isPending ? (discover.variables ?? shownLimit) : shownLimit

  const toggle = (videoId: string) => {
    setSelected((current) => toggleInSet(current, videoId))
  }

  const cancelConfirm = () => {
    returnFocusRef.current = true
    setConfirming(false)
  }

  const confirm = () => {
    if (sentRef.current) return
    sentRef.current = true
    const ids = selectedIds
    processSelection.mutate(ids, {
      onSuccess: (response) => {
        // Every submitted id has a result; only now is the selection released.
        setResults(response)
        setSelected((current) => new Set([...current].filter((id) => !ids.includes(id))))
      },
      onSettled: () => {
        sentRef.current = false
        returnFocusRef.current = true
        setConfirming(false)
      },
    })
  }

  if (isChannelNotFound(channel.error)) return <ChannelNotFound />

  const newIds = items.filter((item) => !item.known).map((item) => item.video_id)
  const total = catalog.data?.total_count ?? null

  return (
    <section className="page">
      <h1>Channel catalog</h1>
      <p className="muted">
        Channel <code>{channelId}</code> · <Link className="link-target" to={`/?channel=${channelId}`}>Videos from this channel</Link> ·{' '}
        <Link className="link-target" to={searchChannelHref([channelId])}>Search this channel</Link> ·{' '}
        <Link to="/channels/add">Add another channel</Link>
      </p>

      {channel.data !== undefined ? (
        <ChannelSection channelId={channelId} detail={channel.data} />
      ) : channel.isError ? (
        <div className="alert alert--danger" role="alert">
          <p>{channelDetailErrorMessage(channel.error)}</p>
          <button className="btn" type="button" onClick={() => void channel.refetch()}>
            Retry
          </button>
        </div>
      ) : (
        <p role="status">Loading channel…</p>
      )}

      <div className="row" role="group" aria-label="Range">
        {CATALOG_RANGES.map(([label, limit]) => (
          <button
            key={limit}
            className={requested === limit ? 'btn btn--primary' : 'btn'}
            type="button"
            aria-pressed={requested === limit}
            disabled={busy}
            onClick={() => loadRange(limit)}
          >
            {label}
          </button>
        ))}
      </div>
      <p className="muted">Show all lists at most 5,000 uploads, newest first.</p>

      {discover.isPending && (
        <p role="status">{catalog.data === undefined ? 'Loading catalog…' : 'Loading range…'}</p>
      )}

      {discover.isError && (
        <div className="alert alert--danger" role="alert">
          <p>{catalogErrorMessage(discover.error)}</p>
          <button
            className="btn"
            type="button"
            onClick={() => loadRange(discover.variables ?? DEFAULT_CATALOG_LIMIT)}
          >
            Retry
          </button>
        </div>
      )}

      {retryMetadata.isError && (
        <p className="alert alert--danger" role="alert">
          {retryMetadataErrorMessage(retryMetadata.error)}
        </p>
      )}

      {catalog.isError && catalog.data !== undefined && (
        <div className="alert alert--danger" role="alert">
          <p>Could not refresh the catalog.</p>
          <button className="btn" type="button" onClick={() => void catalog.refetch()}>
            Retry
          </button>
        </div>
      )}

      {catalog.data !== undefined && (
        <>
          <p>
            {total === null
              ? `${items.length} uploads listed`
              : `Showing ${items.length} of ${total} uploads`}{' '}
            · {newIds.length} new
          </p>

          <div className="card" role="group" aria-label="Selection">
            <div className="row">
              <button
                className="btn"
                type="button"
                disabled={busy || newIds.length === 0}
                onClick={() => setSelected(new Set(newIds))}
              >
                Select all new
              </button>
              <button
                className="btn"
                type="button"
                disabled={busy || selectedIds.length === 0}
                onClick={() => setSelected(new Set())}
              >
                Clear selection
              </button>
              <button
                ref={actionRef}
                className="btn btn--primary"
                type="button"
                disabled={busy || selectedIds.length === 0 || confirming}
                onClick={() => setConfirming(true)}
              >
                {selectedIds.length === 0 ? 'Process selected videos' : processButtonLabel(selectedIds.length)}
              </button>
            </div>
            <p aria-live="polite">
              {selectedIds.length === 0 ? 'No videos selected' : `${selectedIds.length} selected`}
            </p>
            {confirming && (
              <div className="row">
                <p>
                  Process {selectedIds.length} selected video{selectedIds.length === 1 ? '' : 's'} from this
                  channel? Processing may use existing subtitles or download audio and transcribe when needed.
                </p>
                <button
                  ref={confirmRef}
                  className="btn btn--primary"
                  type="button"
                  disabled={processSelection.isPending}
                  onClick={confirm}
                >
                  Confirm processing
                </button>
                <button className="btn" type="button" disabled={processSelection.isPending} onClick={cancelConfirm}>
                  Cancel
                </button>
              </div>
            )}
            {processSelection.isError && (
              <p className="alert alert--danger" role="alert">
                {processErrorMessage(processSelection.error)}
              </p>
            )}
          </div>

          {items.length === 0 ? (
            <p>No uploads were listed for this channel.</p>
          ) : (
            <CatalogRows
              wide={wide}
              items={items}
              selected={selected}
              expanded={expanded}
              disabled={busy}
              retryingId={retryMetadata.isPending ? (retryMetadata.variables ?? null) : null}
              onToggle={toggle}
              onExpand={(id) => setExpanded((current) => toggleInSet(current, id))}
              onRetry={(id) => retryMetadata.mutate(id)}
            />
          )}
        </>
      )}

      <ProcessingResults results={results} />
    </section>
  )
}

type Confirmation = 'unfollow' | 'delete'

/**
 * Follow state and the two costly actions of one channel (#340): unfollow keeps
 * the videos, delete removes them too. Each opens an inline confirmation
 * (design-system 7.7, never a modal) with focus on the safe button.
 */
function ChannelSection({ channelId, detail }: { channelId: string; detail: ChannelDetail }) {
  const navigate = useNavigate()
  const headingId = useId()
  const unfollow = useUnfollowChannel(channelId)
  const del = useDeleteChannel(channelId, (deletedVideos) =>
    navigate('/', { state: { notice: channelDeletedNotice(deletedVideos) } }),
  )
  const [open, setOpen] = useState<Confirmation | null>(null)
  const [announcement, setAnnouncement] = useState('')

  // Set synchronously on click: isPending only turns true on a later render.
  const sentRef = useRef(false)
  const unfollowRef = useRef<HTMLButtonElement>(null)
  const deleteRef = useRef<HTMLButtonElement>(null)
  const keepRef = useRef<HTMLButtonElement>(null)
  const cancelRef = useRef<HTMLButtonElement>(null)
  const statusRef = useRef<HTMLParagraphElement>(null)
  const restoreRef = useRef<Confirmation | null>(null)

  useEffect(() => {
    if (open === 'unfollow') keepRef.current?.focus()
    else if (open === 'delete') cancelRef.current?.focus()
    else if (restoreRef.current !== null) {
      const target = restoreRef.current === 'unfollow' ? unfollowRef : deleteRef
      restoreRef.current = null
      target.current?.focus()
    }
  }, [open])

  useEffect(() => {
    if (announcement !== '') statusRef.current?.focus()
  }, [announcement])

  const busy = unfollow.isPending || del.isPending
  const title = detail.title === null || detail.title === '' ? detail.channel_id : detail.title
  const count = detail.video_count

  const openConfirm = (kind: Confirmation) => {
    unfollow.reset()
    del.reset()
    setOpen(kind)
  }

  const close = () => {
    restoreRef.current = open
    setOpen(null)
  }

  const confirmUnfollow = () => {
    if (sentRef.current) return
    sentRef.current = true
    unfollow.mutate(undefined, {
      onSuccess: (response) => {
        setAnnouncement(`Channel unfollowed${response.backfill === null ? '' : ' · Backfill cancelled'}`)
        setOpen(null)
      },
      // Latched after a success (the channel is no longer followed); only a failure re-arms it.
      onError: () => {
        sentRef.current = false
      },
    })
  }

  const confirmDelete = () => {
    if (sentRef.current) return
    sentRef.current = true
    del.mutate(undefined, {
      // Latched after a success: the page is about to unmount, and between the
      // settled request and the unmount a second click must not send again.
      onError: () => {
        sentRef.current = false
      },
    })
  }

  return (
    <section className="card" aria-labelledby={headingId}>
      <h2 id={headingId}>Channel</h2>
      <p>
        <strong>{title}</strong>
        {detail.handle !== null && (
          <>
            {' '}
            <span className="muted channel-handle">{detail.handle}</span>
          </>
        )}{' '}
        ·{' '}
        {detail.active ? `Following since ${publishedDate(detail.monitor_from) ?? 'an unknown date'}` : 'Not followed'}{' '}
        · {count} video{count === 1 ? '' : 's'} in the Library
      </p>
      {!detail.active && (
        <p>
          New uploads are not checked. Add the channel again to follow it from now on.{' '}
          <Link to="/channels/add">Add a channel</Link>
        </p>
      )}
      <div className="row">
        {detail.active && (
          <button
            ref={unfollowRef}
            className="btn"
            type="button"
            disabled={busy || open === 'unfollow'}
            onClick={() => openConfirm('unfollow')}
          >
            Unfollow channel
          </button>
        )}
        <button
          ref={deleteRef}
          className="btn"
          type="button"
          disabled={busy || open === 'delete'}
          onClick={() => openConfirm('delete')}
        >
          Delete channel and its videos
        </button>
      </div>
      <p ref={statusRef} tabIndex={-1} aria-live="polite">
        {announcement}
      </p>
      {open !== null && (
        <div
          className="row"
          onKeyDown={(e) => {
            if (e.key === 'Escape' && !busy) close()
          }}
        >
          {open === 'unfollow' ? (
            <>
              <p>{unfollowConfirmText(title, count)}</p>
              <button className="btn btn--primary" type="button" disabled={busy} onClick={confirmUnfollow}>
                Confirm unfollow
              </button>
              <button ref={keepRef} className="btn" type="button" disabled={busy} onClick={close}>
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
              <button ref={cancelRef} className="btn" type="button" disabled={busy} onClick={close}>
                Cancel
              </button>
            </>
          )}
        </div>
      )}
      {open === 'unfollow' && unfollow.isError && (
        <p className="alert alert--danger" role="alert">
          {unfollowErrorMessage(unfollow.error)}
        </p>
      )}
      {open === 'delete' && del.isError && (
        <p className="alert alert--danger" role="alert">
          {deleteChannelErrorMessage(del.error)}
        </p>
      )}
    </section>
  )
}

interface RowsProps {
  wide: boolean
  items: readonly CatalogItem[]
  selected: ReadonlySet<string>
  expanded: ReadonlySet<string>
  disabled: boolean
  retryingId: string | null
  onToggle: (videoId: string) => void
  onExpand: (videoId: string) => void
  onRetry: (videoId: string) => void
}

/** The uploads: a table from 640 px up, one card per upload below (#466). */
function CatalogRows(props: RowsProps) {
  const { wide, items, selected, disabled } = props
  const row = (item: CatalogItem, index: number) => {
    const name = item.title ?? item.video_id
    const checked = selected.has(item.video_id) && !item.known
    const rowClass = rowClasses(item, index, checked)
    const description = (
      <DescriptionCell
        item={item}
        name={name}
        expanded={props.expanded.has(item.video_id)}
        retrying={props.retryingId === item.video_id}
        onExpand={() => props.onExpand(item.video_id)}
        onRetry={() => props.onRetry(item.video_id)}
      />
    )
    const status = item.known
      ? knownLabel(item)
      : checked
        ? 'New · Selected'
        : 'New'
    if (!wide) {
      return (
        <CatalogCard
          key={item.video_id}
          name={name}
          href={canonicalVideoUrl(item.video_id)}
          checked={checked}
          disabled={item.known || disabled}
          rowClass={rowClass}
          onToggle={() => props.onToggle(item.video_id)}
          facts={[
            { label: 'Description', value: description },
            { label: 'Published', value: <PublishedCell item={item} /> },
            { label: 'Status', value: status },
          ]}
        />
      )
    }
    return (
      <tr key={item.video_id} className={rowClass}>
        <td>
          <input
            type="checkbox"
            aria-label={`Select ${name}`}
            checked={checked}
            disabled={item.known || disabled}
            onChange={() => props.onToggle(item.video_id)}
          />
        </td>
        <th scope="row" className="catalog-title">
          <TitleLink name={name} href={canonicalVideoUrl(item.video_id)} />
        </th>
        <td className="catalog-description">{description}</td>
        <td>
          <PublishedCell item={item} />
        </td>
        <td>{status}</td>
      </tr>
    )
  }
  if (!wide)
    return (
      <CatalogCards label="Channel uploads">{items.map(row)}</CatalogCards>
    )
  return (
    <div
      className="table-scroll"
      role="region"
      aria-label="Channel uploads"
      tabIndex={0}
    >
      <table className="table catalog-table">
        <caption className="muted">Channel uploads, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Select</th>
            <th scope="col">Title</th>
            <th scope="col">Description</th>
            <th scope="col">Published</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>{items.map(row)}</tbody>
      </table>
    </div>
  )
}

function rowClasses(
  item: CatalogItem,
  index: number,
  checked: boolean,
): string {
  return [
    'catalog-row',
    index % 2 === 0 ? 'catalog-row--even' : 'catalog-row--odd',
    checked ? 'catalog-row--selected' : '',
    item.known ? 'catalog-row--known' : '',
    item.enrichment_state === 'failed' ? 'catalog-row--failed' : '',
  ]
    .filter(Boolean)
    .join(' ')
}

function TitleLink({ name, href }: { name: string; href: string | null }) {
  return href === null ? (
    <>{name}</>
  ) : (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {name}
    </a>
  )
}

function PublishedCell({ item }: { item: CatalogItem }) {
  const date = formatCatalogDate(item.published_at)
  return item.enrichment_state === 'done' &&
    date !== null &&
    item.published_at !== null ? (
    <time dateTime={item.published_at}>{date}</time>
  ) : item.enrichment_state === 'done' ? (
    <>Date unknown</>
  ) : (
    <>—</>
  )
}

function DescriptionCell({
  item,
  name,
  expanded,
  retrying,
  onExpand,
  onRetry,
}: {
  item: CatalogItem
  name: string
  expanded: boolean
  retrying: boolean
  onExpand: () => void
  onRetry: () => void
}) {
  if (item.enrichment_state === 'done')
    return (
      <Description
        text={item.description}
        expanded={expanded}
        onToggle={onExpand}
      />
    )
  if (item.enrichment_state === 'failed') {
    return (
      <>
        <span>Metadata unavailable</span>{' '}
        <button
          className="btn"
          type="button"
          aria-label={`Retry metadata for ${name}`}
          disabled={retrying}
          onClick={onRetry}
        >
          {retrying ? 'Retrying…' : 'Retry'}
        </button>
      </>
    )
  }
  return <span className="muted">Loading metadata…</span>
}

function Description({
  text,
  expanded,
  onToggle,
}: {
  text: string | null
  expanded: boolean
  onToggle: () => void
}) {
  const id = useId()
  if (text === null || text.trim() === '')
    return <span className="muted">No description</span>
  const long = text.length > DESCRIPTION_PREVIEW_CHARS
  return (
    <>
      <span id={id} className="catalog-description-text">
        {long && !expanded
          ? `${text.slice(0, DESCRIPTION_PREVIEW_CHARS)}…`
          : text}
      </span>
      {long && (
        <>
          {' '}
          <button
            className="btn"
            type="button"
            aria-expanded={expanded}
            aria-controls={id}
            onClick={onToggle}
          >
            {expanded ? 'Show less' : 'Show more'}
          </button>
        </>
      )}
    </>
  )
}
function resultText(result: BulkCatalogResult): string {
  switch (result.outcome) {
    case 'queued':
      return `Queued: ${result.video_id}`
    case 'already_known':
      return `Already known: ${result.video_id}`
    case 'rejected':
      return `Rejected: ${result.video_id} — not in this channel catalog`
  }
}

function ProcessingResults({ results }: { results: BulkCatalogResponse | null }) {
  const headingId = useId()
  const count = (outcome: BulkCatalogResult['outcome']) =>
    results?.results.filter((r) => r.outcome === outcome).length ?? 0
  return (
    <>
      <p aria-live="polite">
        {results !== null &&
          `Queued ${count('queued')} · Already known ${count('already_known')} · Rejected ${count('rejected')}`}
      </p>
      {results !== null && (
        <section aria-labelledby={headingId}>
          <h2 id={headingId}>Processing results</h2>
          <ul>
            {results.results.map((result) => (
              <li key={result.video_id}>{resultText(result)}</li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}
