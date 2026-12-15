import { Fragment, useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react'
import { Link, useLocation, useNavigationType, useSearchParams } from 'react-router'
import { formatTimestamp } from '../components/Timestamp'
import { buildMomentHref } from '../lib/moment'
import { ChannelCheckboxes } from '../components/ChannelCheckboxes'
import { useChannels } from '../hooks/useChannels'
import { useDisclosure } from '../hooks/useDisclosure'
import { SearchError, useSearch, type SearchPage } from '../hooks/useSearch'
import { MAX_CHANNELS, publishedDate, toggleChannel } from '../lib/library'
import { KEEP_SCROLL, showListTop } from '../lib/scroll'
import {
  excerptFragments,
  MAX_QUERY_CHARS,
  nextEnabled,
  parseSearchParams,
  searchHref,
  validateQuery,
} from '../lib/search'

type Result = SearchPage['results'][number]

// "Summary" covers TL;DR, topics, claims and the description (one tsvector weight, #168).
const MATCHED_LABELS: Record<Result['matched_in'][number], string> = {
  title: 'Title',
  channel: 'Channel',
  analysis: 'Summary',
  transcript: 'Transcript',
}

// The query and page live in the URL only; TanStack Query owns the server state (architecture §9).
// Everything shown is a React text node: stored text is never parsed as HTML.
export function Search({ maxChannels = MAX_CHANNELS }: { maxChannels?: number } = {}) {
  const [params, setParams] = useSearchParams()
  const { q, page, channels, corrected } = parseSearchParams(params)

  // Invalid q/page are dropped from the URL (replace, not push). This render
  // already ignores them, so nothing invalid is ever requested or shown.
  const fix = corrected === null ? null : corrected.toString()
  useEffect(() => {
    if (fix !== null) setParams(new URLSearchParams(fix), { replace: true })
  }, [fix, setParams])

  const query = useSearch(q, page, channels)
  const headingRef = useRef<HTMLHeadingElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  // Paging, a submit and a click on a result's channel name land the reader on the new list's top once it
  // has navigated (the chip row appears above the heading, so measure after the commit).
  // The chip shows the channel's ID until the channel list arrives and the name is shorter,
  // so the scroll waits for that too: scrolled earlier, the heading would drift up.
  const showTopAfterNavigation = useRef(false)
  const chipsSettled = useRef(false)
  const locationKey = useLocation().key
  const popped = useNavigationType() === 'POP'
  // From idle the list does not exist until the first answer: the page is too short to scroll.
  const listReady = !(q !== null && query.data === undefined && query.isFetching)
  const showTopWhenSettled = () => {
    if (!showTopAfterNavigation.current) return
    if (popped) {
      // Back and Forward restore the earlier position, never the list top.
      showTopAfterNavigation.current = false
      return
    }
    if (!listReady) return
    if (channels.length > 0 && !chipsSettled.current) return
    showTopAfterNavigation.current = false
    showListTop(headingRef.current)
  }
  const onChipsSettled = (settled: boolean) => {
    chipsSettled.current = settled
    if (settled) showTopWhenSettled()
  }
  useEffect(showTopWhenSettled, [locationKey, listReady]) // eslint-disable-line react-hooks/exhaustive-deps

  const goToPage = (target: number) => {
    if (q === null) return
    showTopAfterNavigation.current = true
    setParams(new URLSearchParams(searchHref(q, target, channels)), KEEP_SCROLL)
    // The results stay mounted while the next page loads, so the heading exists. The scroll to
    // the list top is the locationKey effect's, so focusing must not scroll by itself.
    headingRef.current?.focus({ preventScroll: true })
  }

  // The URL moves before React renders it (the router applies a navigation in a transition),
  // so a second tick before the first has rendered would start from a stale `channels` and
  // undo it. `written` holds what the page wrote and this render has not shown yet; the next
  // change starts from its newest entry (the pattern of Channels.tsx).
  const written = useRef<{ keys: string[]; channels: string[] } | null>(null)
  const shown = params.toString()
  useEffect(() => {
    const pending = written.current
    if (pending === null) return
    // Caught up with the last write, or the URL went somewhere else (Back): drop it.
    if (!pending.keys.includes(shown) || pending.keys.at(-1) === shown) written.current = null
  }, [shown])

  // A filter change always resets to page 1 (design-system 7.3) and keeps the scroll position.
  const setChannels = (next: string[]) => {
    const search = searchHref(q, 1, next)
    written.current = { keys: [...(written.current?.keys ?? []), search], channels: next }
    setParams(new URLSearchParams(search), KEEP_SCROLL)
  }
  // A chip removal and "Search all channels" land on the results; the picker keeps focus where it is.
  const focusResults = () => {
    if (q === null) inputRef.current?.focus()
    else headingRef.current?.focus()
  }
  const picker = useDisclosure()
  // The list (and its /channels request) is mounted the first time the panel opens.
  const [listOpened, setListOpened] = useState(false)
  if (picker.open && !listOpened) setListOpened(true)
  // The newest value the page has written, read in handlers only.
  const newest = () => written.current?.channels ?? channels

  const submit = (next: string) => {
    const target = searchHref(next === '' ? null : next, 1, channels)
    if (target === params.toString()) return
    // From idle the heading is mounted by the render this navigation causes.
    showTopAfterNavigation.current = true
    setParams(new URLSearchParams(target), KEEP_SCROLL)
  }

  const data = q === null ? undefined : query.data
  const placeholder = query.isPlaceholderData
  const loading = q !== null && query.isFetching && (data === undefined || placeholder)
  const failed = q !== null && query.isError && !query.isFetching
  const pastEnd = data !== undefined && data.results.length === 0 && data.offset > 0
  const noResults = data !== undefined && data.results.length === 0 && data.offset === 0

  let liveText = ''
  if (failed) liveText = errorText(query.error)
  else if (pastEnd) liveText = 'No results on this page'
  else if (noResults) liveText = channels.length === 0 ? 'No transcripts match this search' : ''
  else if (data !== undefined)
    liveText = `Results ${data.offset + 1}–${data.offset + data.results.length}`

  return (
    <section className="page search">
      <h1>Search</h1>

      <SearchForm
        key={q ?? ''}
        initial={q ?? ''}
        onSubmit={submit}
        inputRef={inputRef}
        extra={
          <button className="btn" type="button" {...picker.buttonProps}>
            {channels.length === 0 ? 'Channels' : `Channels (${channels.length})`}
          </button>
        }
      />

      <div className="card filter-panel" role="group" aria-label="Search in channels" {...picker.panelProps}>
        {listOpened && (
          <ChannelCheckboxes
            selected={channels}
            onToggle={(id) => setChannels(toggleChannel(newest(), id, maxChannels))}
            maxChannels={maxChannels}
            emptyText="No channels yet"
          />
        )}
        {channels.length > 0 && (
          <div>
            <button
              className="btn"
              type="button"
              onClick={() => {
                setChannels([])
                picker.buttonRef.current?.focus()
              }}
            >
              Clear channels
            </button>
          </div>
        )}
      </div>

      {channels.length > 0 && (
        <ChannelChips
          ids={channels}
          onSettled={onChipsSettled}
          onRemove={(id) => {
            setChannels(newest().filter((c) => c !== id))
            focusResults()
          }}
        />
      )}

      {q === null ? (
        <p className="muted">Search what was said in processed videos</p>
      ) : (
        <>
          <h2 ref={headingRef} tabIndex={-1}>
            Results
          </h2>
          <p role="status" aria-live="polite" className="muted">
            {liveText}
            {noResults && channels.length > 0 && (
              <>
                No matches in <ChannelNames ids={channels} />
              </>
            )}
          </p>
          {loading && <p>Searching…</p>}
          {failed && !(query.error instanceof SearchError && query.error.status === 422) && (
            <button type="button" className="btn" onClick={() => void query.refetch()}>
              Retry
            </button>
          )}
          {noResults && (
            <p>
              Common words (like “the”) are ignored, and a search needs at least one word that is
              not excluded with -.
            </p>
          )}
          {noResults && channels.length > 0 && (
            <p>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setChannels([])
                  focusResults()
                }}
              >
                Search all channels
              </button>
            </p>
          )}
          {pastEnd && (
            <p>
              <Link
                to={{ search: searchHref(q, 1, channels) }}
                onClick={() => headingRef.current?.focus()}
              >
                Go to page 1
              </Link>
            </p>
          )}
          {data !== undefined && data.results.length > 0 && (
            <>
              <ol className="search__results">
                {data.results.map((r) => (
                  <ResultItem
                    key={r.video_id}
                    result={r}
                    q={q}
                    onChannelLink={() => {
                      showTopAfterNavigation.current = true
                    }}
                  />
                ))}
              </ol>
              <nav aria-label="Pagination" className="pagination">
                <button
                  type="button"
                  className="btn"
                  disabled={page <= 1 || placeholder || query.isFetching}
                  onClick={() => goToPage(page - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn"
                  disabled={!nextEnabled(page, data.has_more) || placeholder || query.isFetching}
                  onClick={() => goToPage(page + 1)}
                >
                  Next
                </button>
              </nav>
            </>
          )}
        </>
      )}
    </section>
  )
}

// The channel's display name (#449) from the shared channel list, or its ID until the list
// is loaded or when the channel is not in it. Only mounted with a filter, so an unfiltered
// search makes no /channels request.
function useChannelName(): { nameOf: (id: string) => string; settled: boolean } {
  const query = useChannels()
  const listed = query.data?.items
  return {
    nameOf: (id) => listed?.find((c) => c.channel_id === id)?.title ?? id,
    settled: !query.isPending,
  }
}

function ChannelNames({ ids }: { ids: string[] }) {
  const { nameOf } = useChannelName()
  return <>{ids.map(nameOf).join(', ')}</>
}

// The Library's "Active filters" group (design-system 7.4): one chip per channel.
function ChannelChips({
  ids,
  onRemove,
  onSettled,
}: {
  ids: string[]
  onRemove: (id: string) => void
  onSettled: (settled: boolean) => void
}) {
  const { nameOf, settled } = useChannelName()
  useEffect(() => {
    onSettled(settled)
    return () => onSettled(false)
  }, [settled]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="row" role="group" aria-label="Active filters">
      {ids.map((id) => (
        <span key={id} className="row">
          <span>
            Channel: <strong>{nameOf(id)}</strong>
          </span>
          <button
            className="btn"
            type="button"
            aria-label={`Remove channel filter: ${nameOf(id)}`}
            onClick={() => onRemove(id)}
          >
            Remove channel filter
          </button>
        </span>
      ))}
    </div>
  )
}

function errorText(error: unknown): string {
  if (error instanceof SearchError) {
    if (error.status === 503) return 'Search is unavailable right now. Try again shortly.'
    if (error.status === 422) return 'This search could not be run. Try shorter or different words.'
  }
  return 'Could not search'
}

// Keyed by the URL's query, so Back/Forward and a deep link reset the box while
// typing (which does not change the URL) never does.
function SearchForm({
  initial,
  onSubmit,
  inputRef,
  extra,
}: {
  initial: string
  onSubmit: (q: string) => void
  inputRef: RefObject<HTMLInputElement | null>
  extra: ReactNode
}) {
  const [draft, setDraft] = useState(initial)
  const [problem, setProblem] = useState<string | null>(null)
  const inputId = useId()
  const problemId = useId()

  return (
    <form
      role="search"
      className="search__form"
      onSubmit={(e) => {
        e.preventDefault()
        const check = validateQuery(draft)
        if (check.ok) {
          setProblem(null)
          setDraft(check.q)
          onSubmit(check.q)
        } else if (check.reason === 'empty') {
          setProblem(null)
          setDraft('')
          onSubmit('')
        } else {
          setProblem(
            check.reason === 'too_long'
              ? `Search terms are limited to ${MAX_QUERY_CHARS} characters`
              : 'Search terms cannot contain a NUL character',
          )
        }
      }}
    >
      <div className="filters">
        <div className="field search__field">
          <label htmlFor={inputId}>Search transcripts</label>
          <input
            id={inputId}
            ref={inputRef}
            type="search"
            name="q"
            className="input"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            aria-invalid={problem !== null}
            aria-describedby={problem === null ? undefined : problemId}
          />
        </div>
        <button type="submit" className="btn btn--primary">
          Search
        </button>
        {extra}
      </div>
      {problem !== null && (
        <p id={problemId} role="alert" className="alert alert--danger">
          {problem}
        </p>
      )}
    </form>
  )
}

function nonEmpty(s: string | null): string | null {
  return s === null || s.trim() === '' ? null : s
}

function ResultItem({
  result: r,
  q,
  onChannelLink,
}: {
  result: Result
  q: string
  onChannelLink: () => void
}) {
  const fragments = excerptFragments(r.excerpts)
  const channel = nonEmpty(r.channel_title) ?? nonEmpty(r.channel_id) ?? 'Unknown channel'
  // The matched words of the display name (#455); plain text when the channel did not match.
  const channelSpans = (r.channel_match ?? []).filter((s) => s.text !== '')
  const channelName =
    channelSpans.length > 0
      ? channelSpans.map((span, j) =>
          span.match ? <mark key={j}>{span.text}</mark> : <Fragment key={j}>{span.text}</Fragment>,
        )
      : channel
  // The handle shows only when it is why the video matched (#468), marked like the name.
  const handleSpans = (r.channel_handle_match ?? []).filter((s) => s.text !== '')
  const handle =
    handleSpans.length > 0 ? (
      <span>
        {handleSpans.map((span, j) =>
          span.match ? <mark key={j}>{span.text}</mark> : <Fragment key={j}>{span.text}</Fragment>,
        )}
      </span>
    ) : null
  return (
    <li className="search__result card">
      <h3 className="search__title">
        <Link to={`/videos/${encodeURIComponent(r.video_id)}`}>{nonEmpty(r.title) ?? r.video_id}</Link>
      </h3>
      <div className="muted">
        {r.channel_id === null ? (
          <span>{channelName}</span>
        ) : (
          // Replaces the filter with this one channel (#467); the label starts with the visible
          // text (label in name) and leaves the marks out.
          <Link
            to={{ search: searchHref(q, 1, [r.channel_id]) }}
            {...KEEP_SCROLL}
            className="search__channel"
            aria-label={`${channel}, search only in this channel`}
            onClick={onChannelLink}
          >
            {channelName}
          </Link>
        )}
        {handle !== null && <> {handle}</>}{' '}
        · <span>{publishedDate(r.published_at) ?? 'Date unknown'}</span>
        {r.unavailable !== null && (
          <>
            {' '}
            · <span>Unavailable on YouTube</span>
          </>
        )}
      </div>
      {r.matched_in.length > 0 && (
        <div className="muted search__matched">
          Matched in:{' '}
          {r.matched_in.map((field, i) => (
            <Fragment key={field}>
              {i > 0 && ' · '}
              <span>{MATCHED_LABELS[field]}</span>
            </Fragment>
          ))}
        </div>
      )}
      {fragments.length > 0 && (
        <p>
          {fragments.map((fragment, i) => (
            <Fragment key={i}>
              {i > 0 && ' … '}
              {fragment.spans.map((span, j) =>
                span.match ? <mark key={j}>{span.text}</mark> : <Fragment key={j}>{span.text}</Fragment>,
              )}
              <TimestampLink videoId={r.video_id} startSec={fragment.startSec} />
            </Fragment>
          ))}
        </p>
      )}
    </li>
  )
}

// The link form of a timestamp: opens the detail view at that moment (#110).
// The href comes from #129's single `buildMomentHref`.
function TimestampLink({ videoId, startSec }: { videoId: string; startSec: number | null }) {
  const href = buildMomentHref(videoId, startSec)
  if (href === null || startSec === null) return null
  const label = formatTimestamp(startSec)
  return (
    <>
      {' '}
      <Link to={href} className="timestamp" aria-label={`Open at ${label}`}>
        <time>{label}</time>
      </Link>
    </>
  )
}
