import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import type { components } from '../api'
import { isRestoreConflict, restoreErrorMessage, useDeletedVideos } from '../hooks/useDeletedVideos'
import { useSubmitVideo } from '../hooks/useSubmitVideo'
import { ApiError } from '../hooks/useVideos'
import { canonicalVideoUrl } from '../lib/channelCatalog'
import { KEEP_SCROLL, showListTop } from '../lib/scroll'
import { NARROW_LAYOUT_QUERY, useMediaQuery } from '../lib/useMediaQuery'
import { formatUtc } from '../lib/ops'

type DeletedVideoItem = components['schemas']['DeletedVideoItem']

export const DELETED_PAGE_SIZE = 50
const BUSY_TEXT = 'Still stopping its processing. Try again in a minute.'

function parsePage(raw: string | null): number {
  if (raw === null || !/^[1-9][0-9]{0,6}$/.test(raw)) return 1
  return Number(raw)
}

function itemTitle(item: DeletedVideoItem): string {
  return item.title === null || item.title === '' ? item.video_id : item.title
}

// The trash view of deletion tombstones (#236, design-system 7.14). Page state
// lives in the URL; TanStack Query owns the server state. `pageSize` is
// injectable so tests need only a few rows.
export function RecentlyDeleted({ pageSize = DELETED_PAGE_SIZE }: { pageSize?: number } = {}) {
  const [params, setParams] = useSearchParams()
  const page = parsePage(params.get('page'))
  const q = useDeletedVideos(page, pageSize)
  const [restored, setRestored] = useState<string | null>(null)
  const liveRef = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    if (restored !== null) liveRef.current?.focus()
  }, [restored])

  const data = q.data
  const offset = (page - 1) * pageSize
  const switching = q.isPlaceholderData
  const pastEnd = data !== undefined && data.total > 0 && data.items.length === 0
  const lastPage = data === undefined ? 1 : Math.max(1, Math.ceil(data.total / pageSize))
  const hasNext = data !== undefined && offset + data.items.length < data.total
  const resultsRef = useRef<HTMLParagraphElement>(null)
  const goTo = (n: number) => {
    setParams(n <= 1 ? {} : { page: String(n) }, KEEP_SCROLL)
    showListTop(resultsRef.current)
  }

  return (
    <section className="page">
      <h1>Recently deleted</h1>
      <p>
        Deleted videos are gone for good. Restoring one adds it again and processes it from the start; its
        earlier summaries are not recovered.
      </p>
      <p ref={liveRef} tabIndex={-1} aria-live="polite">
        {restored}
      </p>

      {q.isError ? (
        <div className="alert alert--danger" role="alert">
          <p>
            {q.error instanceof ApiError && q.error.status === 503
              ? 'The database is unavailable. Try again shortly.'
              : 'Could not load deleted videos'}
          </p>
          <button className="btn btn--primary" type="button" onClick={() => void q.refetch()}>
            Retry
          </button>
        </div>
      ) : (
        <>
          {(q.isFetching && data === undefined) || switching ? (
            <p className="muted" role="status">
              Loading…
            </p>
          ) : null}
          <p ref={resultsRef} className="muted" role="status" aria-label="Results" aria-live="polite">
            {data !== undefined && data.items.length > 0
              ? `${offset + 1}–${offset + data.items.length} of ${data.total}`
              : ''}
          </p>
          {data !== undefined && data.total === 0 && <p>No deleted videos</p>}
          {pastEnd && (
            <p>
              <span>No videos on this page</span>{' '}
              <button className="btn" type="button" onClick={() => goTo(lastPage)}>
                Go to the last page
              </button>
            </p>
          )}

          {data !== undefined && data.items.length > 0 && (
            <DeletedList items={data.items} onRestored={setRestored} />
          )}

          <nav className="pagination" aria-label="Pagination">
            <button className="btn" type="button" disabled={page <= 1 || switching} onClick={() => goTo(page - 1)}>
              Previous
            </button>
            <button
              className="btn btn--primary"
              type="button"
              disabled={!hasNext || switching}
              onClick={() => goTo(page + 1)}
            >
              Next
            </button>
          </nav>
        </>
      )}
    </section>
  )
}

/** What the owner may have open on one row; lives in DeletedList so it survives the table/cards switch. */
interface RowUi {
  confirming: boolean
  done: boolean
  conflict: boolean
  busy: boolean
  error: unknown
}

const IDLE: RowUi = { confirming: false, done: false, conflict: false, busy: false, error: null }

/** The rows: a table from 640 px up (NARROW_LAYOUT_QUERY, #466), a list of cards below (or when matchMedia is missing: the table). */
function DeletedList({ items, onRestored }: { items: DeletedVideoItem[]; onRestored: (text: string) => void }) {
  const wide = useMediaQuery(NARROW_LAYOUT_QUERY, true)
  const client = useQueryClient()
  const submit = useSubmitVideo()
  const [ui, setUi] = useState<Record<string, RowUi>>({})
  // Set synchronously on click: `busy` only turns true on a later render.
  const sent = useRef(new Set<string>())

  const patch = (id: string, p: Partial<RowUi>) => setUi((u) => ({ ...u, [id]: { ...(u[id] ?? IDLE), ...p } }))

  // A row that left the list (restored, then refetched) starts clean if it comes back.
  const [seen, setSeen] = useState(items)
  if (seen !== items) {
    setSeen(items)
    const ids = new Set(items.map((i) => i.video_id))
    setUi((u) => Object.fromEntries(Object.entries(u).filter(([id]) => ids.has(id))))
  }

  const confirm = (item: DeletedVideoItem) => {
    const id = item.video_id
    if (sent.current.has(id)) return
    sent.current.add(id)
    patch(id, { busy: true, error: null })
    submit
      .mutateAsync({ url: id })
      .then(
        () => {
          patch(id, { done: true, confirming: false })
          onRestored(`Restored ${itemTitle(item)}: processing again`)
        },
        (error: unknown) => {
          if (isRestoreConflict(error)) {
            patch(id, { conflict: true, confirming: false })
            void client.invalidateQueries({ queryKey: ['deleted-videos'] })
          } else patch(id, { error })
        },
      )
      .finally(() => {
        sent.current.delete(id)
        patch(id, { busy: false })
      })
  }

  const rows = items.map((item) => (
    <DeletedItem
      key={item.video_id}
      card={!wide}
      item={item}
      ui={ui[item.video_id] ?? IDLE}
      patch={(p) => patch(item.video_id, p)}
      onConfirm={() => confirm(item)}
    />
  ))

  if (!wide) {
    return (
      <div className="card card--flush" role="region" aria-label="Deleted videos">
        <ul className="deleted__cards">{rows}</ul>
      </div>
    )
  }
  return (
    <div className="card card--flush table-scroll" role="region" aria-label="Deleted videos" tabIndex={0}>
      <table className="table deleted-table">
        <thead>
          <tr>
            <th scope="col">Title</th>
            <th scope="col">Channel</th>
            <th scope="col">Deleted</th>
            <th scope="col">Action</th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  )
}

function DeletedItem({
  card,
  item,
  ui,
  patch,
  onConfirm,
}: {
  card: boolean
  item: DeletedVideoItem
  ui: RowUi
  patch: (p: Partial<RowUi>) => void
  onConfirm: () => void
}) {
  const { confirming, done, conflict, busy } = ui
  const restoreRef = useRef<HTMLButtonElement>(null)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const returnFocusRef = useRef(false)
  const title = itemTitle(item)
  const href = canonicalVideoUrl(item.video_id)

  // Focus follows the confirmation: into it when it opens (also when the layout
  // switches under an open one), back to Restore on Cancel or Escape.
  useEffect(() => {
    if (confirming) confirmRef.current?.focus()
    else if (returnFocusRef.current) {
      returnFocusRef.current = false
      restoreRef.current?.focus()
    }
  }, [confirming])

  const close = () => {
    returnFocusRef.current = true
    patch({ confirming: false })
  }

  const blocked = conflict || !item.restorable
  const youtube =
    href !== null ? (
      <a href={href} target="_blank" rel="noopener noreferrer">
        Open on YouTube
      </a>
    ) : null
  const channel = item.channel_title ?? item.channel_id ?? 'Unknown channel'
  const deleted = <time dateTime={item.deleted_at}>{formatUtc(item.deleted_at)}</time>
  const action = (
    <>
      <div aria-live="polite">
        {done ? (
          <>
            <span>Restored: processing again</span> <Link to={`/videos/${item.video_id}`}>Open video</Link>
          </>
        ) : blocked ? (
          <span>{BUSY_TEXT}</span>
        ) : null}
      </div>
      {!blocked && !done && !confirming && (
        <button
          ref={restoreRef}
          className="btn"
          type="button"
          aria-label={`Restore ${title}`}
          onClick={() => patch({ confirming: true, error: null })}
        >
          Restore
        </button>
      )}
      {confirming && (
        <div className={card ? 'deleted__confirm' : 'row'}>
          <p>Restore {title}? It is processed again from the start, which can take a while.</p>
          <button ref={confirmRef} className="btn btn--primary" type="button" disabled={busy} onClick={onConfirm}>
            Confirm restore
          </button>
          <button className="btn" type="button" disabled={busy} onClick={close}>
            Cancel
          </button>
          {ui.error !== null && (
            <p className="alert alert--danger" role="alert">
              {restoreErrorMessage(ui.error)}
            </p>
          )}
        </div>
      )}
    </>
  )
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape' && confirming && !busy) close()
  }

  if (card) {
    const facts: [string, React.ReactNode][] = [
      ['Channel', channel],
      ['Deleted', deleted],
    ]
    return (
      <li className="deleted__card">
        <p className="deleted__head">
          <span className="deleted__title">{title}</span> {youtube}
        </p>
        <dl className="deleted__facts">
          {facts.map(([label, value]) => (
            <div key={label} className="deleted__fact">
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
          <div className="deleted__fact" onKeyDown={onKeyDown}>
            <dt>Action</dt>
            <dd>{action}</dd>
          </div>
        </dl>
      </li>
    )
  }

  return (
    <tr>
      <td>
        {title}
        {youtube !== null && <> {youtube}</>}
      </td>
      <td>{channel}</td>
      <td>{deleted}</td>
      <td onKeyDown={onKeyDown}>{action}</td>
    </tr>
  )
}
