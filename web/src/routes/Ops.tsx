import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import { KEEP_SCROLL, showListTop } from '../lib/scroll'
import { NARROW_LAYOUT_QUERY, useMediaQuery } from '../lib/useMediaQuery'
import { JobProgress } from '../components/JobProgress'
import {
  OpsError,
  useBulkRetry,
  useCancelVideo,
  useOpsChannels,
  useOpsJobs,
  useQueueDepth,
  useRetryJob,
  type JobOut,
  type OpsChannelOut,
} from '../hooks/useOps'
import {
  bulkIncludesTranscribe,
  bulkRetryErrorMessage,
  bulkRetryMessage,
  bulkScopeLabel,
  canCancel,
  collapseError,
  depthTable,
  ERROR_CLASSES,
  errorClassInfo,
  formatUtc,
  isCancelling,
  isDefaultFilters,
  JOB_KINDS,
  JOB_STATES,
  NO_CLASS,
  opsSearch,
  parseOpsParams,
  stateBadgeClass,
  stateLabel,
  type DepthTable,
  type OpsFilters,
  CANCEL_WAIT_SEC,
  WIDE_QUERY,
} from '../lib/ops'

// Plain semantic HTML on purpose: styling is #132. Filters and the cursor live
// in the URL only; TanStack Query owns the server state (architecture §9).
// Everything shown is a React text node: stored text is never parsed as HTML.
const CANCEL_OVERDUE_NOTE = ' · not acknowledged by the worker yet; check the worker logs'

export function Ops() {
  const [params, setParams] = useSearchParams()
  const { filters, before, corrected } = parseOpsParams(params)

  // Invalid parameters are dropped from the URL (replace, not push). This render
  // already ignores them, so nothing invalid is ever requested or shown.
  const fix = corrected === null ? null : corrected.toString()
  useEffect(() => {
    if (fix !== null) setParams(new URLSearchParams(fix), { replace: true })
  }, [fix, setParams])

  const depth = useQueueDepth()
  const channels = useOpsChannels()
  const jobs = useOpsJobs(filters, before)
  const [result, setResult] = useState<{ jobId: number; message: string } | null>(null)
  const depthId = useId()
  const channelsId = useId()
  const jobsId = useId()

  const go = (f: OpsFilters, cursor: number | null) => {
    setResult(null)
    const next = opsSearch(f, cursor)
    if (next !== params.toString()) setParams(new URLSearchParams(next), KEEP_SCROLL)
  }

  const jobsRef = useRef<HTMLHeadingElement>(null)
  const goPage = (f: OpsFilters, cursor: number | null) => {
    go(f, cursor)
    showListTop(jobsRef.current)
  }

  const data = jobs.data
  const placeholder = jobs.isPlaceholderData
  const loadingJobs = jobs.isPending || (jobs.isFetching && placeholder)
  const rowVanished = result !== null && !(data?.items ?? []).some((j) => j.id === result.jobId)
  const table = depth.data === undefined ? null : depthTable(depth.data.queue)

  return (
    <section className="page ops">
      <h1>Ops</h1>
      <p>
        <button
          className="btn"
          type="button"
          onClick={() => {
            setResult(null)
            void depth.refetch()
            void channels.refetch()
            void jobs.refetch()
          }}
        >
          Refresh
        </button>
      </p>

      <section className="ops__section" aria-labelledby={depthId}>
        <h2 id={depthId}>Queue depth</h2>
        {depth.isPending && <p className="muted">Loading queue depth…</p>}
        {depth.isError && (
          <p className="alert alert--danger" role="alert">
            {depth.error instanceof OpsError && depth.error.status === 503
              ? 'Queue depth unavailable: the database is down'
              : 'Could not load queue depth'}{' '}
            <button className="btn" type="button" onClick={() => void depth.refetch()}>
              Retry
            </button>
          </p>
        )}
        {table !== null && (
          <>
            <p className="muted">{table.deadTotal === 0 ? 'No dead jobs' : `${table.deadTotal} dead ${table.deadTotal === 1 ? 'job' : 'jobs'}`}</p>
            <DepthList table={table} />
          </>
        )}
      </section>

      <section className="ops__section" aria-labelledby={channelsId}>
        <h2 id={channelsId}>Channels needing attention</h2>
        {channels.isPending && <p className="muted" role="status">Loading channels…</p>}
        {channels.isError && (
          <p className="alert alert--danger" role="alert">
            {channels.error instanceof OpsError && channels.error.status === 503
              ? 'The database is unavailable. Try again shortly.'
              : 'Could not load channels'}{' '}
            <button type="button" onClick={() => void channels.refetch()}>
              Retry
            </button>
          </p>
        )}
        {channels.data !== undefined && channels.data.items.length === 0 && <p className="muted">No channels need attention</p>}
        {channels.data !== undefined && channels.data.items.length > 0 && <ChannelsList items={channels.data.items} />}
      </section>

      <section className="ops__section" aria-labelledby={jobsId}>
        <h2 id={jobsId} ref={jobsRef}>Jobs</h2>
        <Filters filters={filters} onChange={(f) => go(f, null)} />
        {filters.state === 'dead' && (
          <BulkRetry key={`${filters.kind}|${filters.errorClass}`} filters={filters} onAction={() => setResult(null)} />
        )}
        <p className="muted" aria-live="polite">{rowVanished ? result.message : ''}</p>
        {loadingJobs && <p className="muted">Loading jobs…</p>}
        {jobs.isError && (
          <p className="alert alert--danger" role="alert">
            {jobs.error instanceof OpsError && jobs.error.status === 503
              ? 'The database is unavailable. Try again shortly.'
              : 'Could not load jobs'}{' '}
            <button className="btn" type="button" onClick={() => void jobs.refetch()}>
              Retry
            </button>
          </p>
        )}
        {data !== undefined && (
          <>
            {data.items.length === 0 && !placeholder && (
              <p className="muted">
                {isDefaultFilters(filters) ? 'No dead jobs' : 'No jobs match these filters'}{' '}
                {!isDefaultFilters(filters) && (
                  <button
                    className="btn"
                    type="button"
                    onClick={() => go({ state: 'dead', kind: null, errorClass: null }, null)}
                  >
                    Reset filters
                  </button>
                )}
              </p>
            )}
            {data.items.length > 0 && (
              <JobsList
                items={data.items}
                result={result}
                onResult={(jobId, message) => setResult({ jobId, message })}
                onAction={() => setResult(null)}
              />
            )}
            <nav className="pagination" aria-label="Pagination">
              <button
                className="btn"
                type="button"
                disabled={data.next_before_id === null || placeholder}
                onClick={() => data.next_before_id !== null && goPage(filters, data.next_before_id)}
              >
                Older
              </button>{' '}
              <button className="btn" type="button" disabled={before === null || placeholder} onClick={() => goPage(filters, null)}>
                Newest
              </button>
            </nav>
          </>
        )}
      </section>
    </section>
  )
}

/** The queue depth: a table from 640 px up (NARROW_LAYOUT_QUERY, #466), one card per kind below (or when matchMedia is missing: the table). */
function DepthList({ table }: { table: DepthTable }) {
  const wide = useMediaQuery(NARROW_LAYOUT_QUERY, true)
  if (!wide) {
    return (
      <div className="card card--flush" role="region" aria-label="Queue depth by kind">
        <ul className="ops__cards">
          {table.kinds.map((k) => (
            <li key={k} className="ops__job">
              <p className="ops__job-head ops__depth-kind">{k}</p>
              <dl className="ops__facts">
                {table.states.map((s) => (
                  <div key={s} className="ops__fact">
                    <dt>{s}</dt>
                    <dd>{table.count(k, s)}</dd>
                  </div>
                ))}
              </dl>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return (
    <div className="card card--flush table-scroll" role="region" aria-label="Queue depth by kind" tabIndex={0}>
      <table className="table ops__depth">
        <thead>
          <tr>
            <th scope="col">Kind</th>
            {table.states.map((s) => (
              <th key={s} scope="col">
                {s}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.kinds.map((k) => (
            <tr key={k}>
              <th scope="row">{k}</th>
              {table.states.map((s) => (
                <td key={s}>{table.count(k, s)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const GAP_COPY = {
  suspected: 'Possible feed gap awaiting reconciliation',
  no_anchor: 'Feed gap could not be recovered: no safe anchor',
  listing_window_exhausted: 'Feed gap may continue beyond the reconciliation window',
} as const

/** Channels needing attention: a table from 640 px up (NARROW_LAYOUT_QUERY, #466), one card per channel below (or when matchMedia is missing: the table). */
function ChannelsList({ items }: { items: OpsChannelOut[] }) {
  const wide = useMediaQuery(NARROW_LAYOUT_QUERY, true)
  if (!wide) {
    return (
      <div className="card card--flush" role="region" aria-label="Channels needing attention table">
        <ul className="ops__cards">
          {items.map((channel) => (
            <ChannelCard key={channel.channel_id} channel={channel} />
          ))}
        </ul>
      </div>
    )
  }
  return (
    <div role="region" aria-label="Channels needing attention table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th scope="col">Channel</th>
            <th scope="col">Conditions</th>
            <th scope="col">Detected</th>
            <th scope="col">Guidance</th>
          </tr>
        </thead>
        <tbody>
          {items.map((channel) => (
            <ChannelRow key={channel.channel_id} channel={channel} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ChannelConditions({ channel }: { channel: OpsChannelOut }) {
  const gap = channel.feed_gap_reason
  return (
    <>
      {channel.poll_failing_since !== null && <p>RSS polling failure ({channel.poll_failures})</p>}
      {gap !== null && <p>{GAP_COPY[gap]}</p>}
    </>
  )
}

function ChannelDetected({ channel }: { channel: OpsChannelOut }) {
  return (
    <>
      {channel.poll_failing_since !== null && <time dateTime={channel.poll_failing_since}>{formatUtc(channel.poll_failing_since)}</time>}
      {channel.poll_failing_since !== null && channel.feed_gap_detected_at !== null && ' · '}
      {channel.feed_gap_detected_at !== null && <time dateTime={channel.feed_gap_detected_at}>{formatUtc(channel.feed_gap_detected_at)}</time>}
    </>
  )
}

function ChannelGuidance({ channel }: { channel: OpsChannelOut }) {
  if (channel.feed_gap_reason === null) return null
  return (
    <>
      <p>Run a channel backfill to recover older uploads</p>
      <code>POST /api/channels/{channel.channel_id}/backfill</code>
    </>
  )
}

function ChannelRow({ channel }: { channel: OpsChannelOut }) {
  return (
    <tr>
      <th scope="row">{channel.title ?? channel.channel_id}</th>
      <td>
        <ChannelConditions channel={channel} />
      </td>
      <td>
        <ChannelDetected channel={channel} />
      </td>
      <td>
        <ChannelGuidance channel={channel} />
      </td>
    </tr>
  )
}

function ChannelCard({ channel }: { channel: OpsChannelOut }) {
  return (
    <li className="ops__job ops__attention">
      <p className="ops__job-head ops__depth-kind">{channel.title ?? channel.channel_id}</p>
      <dl className="ops__facts">
        <div className="ops__fact">
          <dt>Conditions</dt>
          <dd>
            <ChannelConditions channel={channel} />
          </dd>
        </div>
        <div className="ops__fact">
          <dt>Detected</dt>
          <dd>
            <ChannelDetected channel={channel} />
          </dd>
        </div>
        {channel.feed_gap_reason !== null && (
          <div className="ops__fact">
            <dt>Guidance</dt>
            <dd>
              <ChannelGuidance channel={channel} />
            </dd>
          </div>
        )}
      </dl>
    </li>
  )
}

function Filters({ filters, onChange }: { filters: OpsFilters; onChange: (f: OpsFilters) => void }) {
  const stateId = useId()
  const kindId = useId()
  const classId = useId()
  return (
    <form className="card filters" onSubmit={(e) => e.preventDefault()}>
      <div className="field">
      <label htmlFor={stateId}>State</label>
      <select
        className="input"
        id={stateId}
        value={filters.state}
        onChange={(e) => {
          const state = JOB_STATES.find((s) => s === e.target.value)
          if (state !== undefined) onChange({ ...filters, state })
        }}
      >
        {JOB_STATES.map((s) => (
          <option key={s} value={s}>
            {s}
          </option>
        ))}
      </select>
      </div>
      <div className="field">
      <label htmlFor={kindId}>Kind</label>
      <select
        className="input"
        id={kindId}
        value={filters.kind ?? ''}
        onChange={(e) => onChange({ ...filters, kind: JOB_KINDS.find((k) => k === e.target.value) ?? null })}
      >
        <option value="">Any</option>
        {JOB_KINDS.map((k) => (
          <option key={k} value={k}>
            {k}
          </option>
        ))}
      </select>
      </div>
      <div className="field">
      <label htmlFor={classId}>Error class</label>
      <select
        className="input"
        id={classId}
        value={filters.errorClass ?? ''}
        onChange={(e) => {
          const v = e.target.value
          onChange({
            ...filters,
            errorClass: v === NO_CLASS ? NO_CLASS : (ERROR_CLASSES.find((c) => c === v) ?? null),
          })
        }}
      >
        <option value="">Any</option>
        {ERROR_CLASSES.map((c) => (
          <option key={c} value={c}>
            {c}
          </option>
        ))}
        <option value={NO_CLASS}>No class</option>
      </select>
      </div>
    </form>
  )
}

/** "Retry all matching" (#161): a dry run counts the jobs, an inline confirmation names the scope, Confirm retries. */
function BulkRetry({ filters, onAction }: { filters: OpsFilters; onAction: () => void }) {
  const { preview, run } = useBulkRetry()
  const [count, setCount] = useState<number | null>(null)
  const [note, setNote] = useState<{ text: string; error: boolean } | null>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef(false)
  // Set synchronously on click: isPending only turns true on a later tick.
  const sent = useRef(false)
  const confirming = count !== null
  const busy = preview.isPending || run.isPending

  // Focus follows the confirmation: into it when it opens, back out on Cancel.
  useEffect(() => {
    if (confirming) confirmRef.current?.focus()
    else if (restoreFocus.current) {
      restoreFocus.current = false
      triggerRef.current?.focus()
    }
  }, [confirming])

  const fail = (error: unknown) =>
    setNote({ text: bulkRetryErrorMessage(error instanceof OpsError ? error.status : null), error: true })

  const open = () => {
    if (sent.current) return
    sent.current = true
    onAction()
    setNote(null)
    preview.mutate(filters, {
      onSuccess: (out) => {
        if (out.retried === 0) setNote({ text: 'No dead jobs match these filters.', error: false })
        else setCount(out.retried)
      },
      onError: fail,
      onSettled: () => {
        sent.current = false
      },
    })
  }

  const confirm = () => {
    if (sent.current) return
    sent.current = true
    run.mutate(filters, {
      onSuccess: (out) => setNote({ text: bulkRetryMessage(out), error: false }),
      onError: fail,
      onSettled: () => {
        sent.current = false
        setCount(null)
      },
    })
  }

  return (
    <div>
      {confirming ? (
        <div className="ops__confirm">
          <p>
            Retry {count} {count === 1 ? 'job' : 'jobs'} ({bulkScopeLabel(filters)})?
            {bulkIncludesTranscribe(filters) && ' A transcription can take hours of CPU.'}
          </p>
          <button className="btn btn--primary" type="button" ref={confirmRef} disabled={busy} onClick={confirm}>
            Confirm retry
          </button>{' '}
          <button
            className="btn"
            type="button"
            disabled={busy}
            onClick={() => {
              restoreFocus.current = true
              setCount(null)
            }}
          >
            Cancel
          </button>
        </div>
      ) : (
        <button className="btn" type="button" ref={triggerRef} disabled={busy} onClick={open}>
          Retry all matching
        </button>
      )}
      <p className={note?.error ? 'alert alert--danger' : 'muted'} aria-live="polite">
        {note?.text ?? ''}
      </p>
    </div>
  )
}

/** What the owner has open on one job; kept above the layout so a table <-> cards switch loses nothing. */
interface JobUi {
  confirming: boolean
  cancelling: boolean
  expanded: boolean
  retrying: boolean
  cancelBusy: boolean
}
const IDLE: JobUi = {
  confirming: false,
  cancelling: false,
  expanded: false,
  retrying: false,
  cancelBusy: false,
}

/** The jobs region: a table from 1152 px up (WIDE_QUERY, #465), a list of cards below (or when matchMedia is missing: the table). */
function JobsList({
  items,
  result,
  onResult,
  onAction,
}: {
  items: JobOut[]
  result: { jobId: number; message: string } | null
  onResult: (jobId: number, message: string) => void
  onAction: () => void
}) {
  const wide = useMediaQuery(WIDE_QUERY, true)
  const [ui, setUi] = useState<Record<number, JobUi>>({})
  const retry = useRetryJob(onResult)
  const cancel = useCancelVideo(onResult)
  // Set synchronously on click: the busy flags only turn true on a later render.
  const sent = useRef(new Set<string>())

  const patch = (id: number, p: Partial<JobUi>) => setUi((u) => ({ ...u, [id]: { ...(u[id] ?? IDLE), ...p } }))

  const confirmRetry = (j: JobOut) => {
    const key = `r${j.id}`
    if (sent.current.has(key)) return
    sent.current.add(key)
    onAction()
    patch(j.id, { retrying: true })
    void retry
      .mutateAsync(j.id)
      .catch(() => undefined) // the hook reports a failure through onResult
      .finally(() => {
        sent.current.delete(key)
        patch(j.id, { retrying: false, confirming: false })
      })
  }

  const confirmCancel = (j: JobOut) => {
    const key = `c${j.id}`
    if (sent.current.has(key)) return
    sent.current.add(key)
    onAction()
    patch(j.id, { cancelBusy: true })
    void cancel
      .mutateAsync({ jobId: j.id, videoId: j.video_id })
      .catch(() => undefined)
      .finally(() => {
        sent.current.delete(key)
        patch(j.id, { cancelBusy: false, cancelling: false })
      })
  }

  const rows = items.map((j) => (
    <JobItem
      key={j.id}
      card={!wide}
      job={j}
      ui={ui[j.id] ?? IDLE}
      message={result?.jobId === j.id ? result.message : ''}
      patch={(p) => patch(j.id, p)}
      onAction={onAction}
      onConfirmRetry={() => confirmRetry(j)}
      onConfirmCancel={() => confirmCancel(j)}
    />
  ))

  if (!wide) {
    return (
      <div className="card card--flush" role="region" aria-label="Jobs list">
        <ul className="ops__cards">{rows}</ul>
      </div>
    )
  }
  return (
    <div className="card card--flush table-scroll" role="region" aria-label="Jobs list" tabIndex={0}>
      <table className="table ops__jobs">
        <thead>
          <tr>
            <th scope="col">Job</th>
            <th scope="col">Video</th>
            <th scope="col">Kind</th>
            <th scope="col">State</th>
            <th scope="col">Progress</th>
            <th scope="col">Attempts</th>
            <th scope="col">Error class</th>
            <th scope="col">Time</th>
            <th scope="col">Actions</th>
            <th scope="col">Last error</th>
          </tr>
        </thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  )
}

/** Mirrors what JobProgress renders: only a transcribe job with figures shows any. */
function hasProgress(j: JobOut): boolean {
  if (j.kind !== 'transcribe' || j.progress == null) return false
  if (j.state === 'pending') return j.progress.estimated_sec != null
  return j.state === 'running'
}

function JobItem({
  card,
  job: j,
  ui,
  message,
  patch,
  onAction,
  onConfirmRetry,
  onConfirmCancel,
}: {
  card: boolean
  job: JobOut
  ui: JobUi
  message: string
  patch: (p: Partial<JobUi>) => void
  onAction: () => void
  onConfirmRetry: () => void
  onConfirmCancel: () => void
}) {
  const { confirming, cancelling, expanded } = ui
  const cancelRef = useRef<HTMLButtonElement>(null)
  const confirmCancelRef = useRef<HTMLButtonElement>(null)
  const restoreCancelFocus = useRef(false)
  const retryRef = useRef<HTMLButtonElement>(null)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const restoreFocus = useRef(false)

  // Focus follows the confirmation: into it when it opens (also when the layout
  // switches under an open one), back out on Cancel.
  useEffect(() => {
    if (confirming) confirmRef.current?.focus()
    else if (restoreFocus.current) {
      restoreFocus.current = false
      retryRef.current?.focus()
    }
  }, [confirming])

  useEffect(() => {
    if (cancelling) confirmCancelRef.current?.focus()
    else if (restoreCancelFocus.current) {
      restoreCancelFocus.current = false
      cancelRef.current?.focus()
    }
  }, [cancelling])

  const cls = errorClassInfo(j.error_class)
  const collapsed = collapseError(j.last_error)
  const finished = j.finished_at !== null
  const videoName = j.video_title ?? j.video_id
  const busy = ui.retrying
  const cancelBusy = ui.cancelBusy

  const videoLink = <Link to={`/videos/${encodeURIComponent(j.video_id)}`} title={videoName}>{videoName}</Link>
  const state = (
    <>
      <span className={stateBadgeClass(j)}>{stateLabel(j)}</span>
      {isCancelling(j) && j.cancel_requested_at != null && (
        <>
          {' '}
          <small className="muted">
            Cancel requested <time dateTime={j.cancel_requested_at}>{formatUtc(j.cancel_requested_at)}</time>
            {j.cancel_overdue ? CANCEL_OVERDUE_NOTE : ` · waiting for the worker (up to ${CANCEL_WAIT_SEC} s)`}
          </small>
        </>
      )}
    </>
  )
  const progress = <JobProgress kind={j.kind} state={j.state} progress={j.progress ?? null} />
  const errorClass = (
    <>
      <span>{cls.label}</span>
      {cls.hint !== null && (
        <>
          {' '}
          <small className="muted">{cls.hint}</small>
        </>
      )}
    </>
  )
  const time = (
    <>
      <span>{formatUtc(finished ? j.finished_at : j.created_at)}</span>{' '}
      <small className="muted">{finished ? 'finished' : 'created'}</small>
    </>
  )
  const retryButtons =
    j.state === 'dead' &&
    (confirming ? (
      <div className="ops__confirm">
        <p>
          Retry job #{j.id} ({j.kind}) for {videoName}?
          {j.kind === 'transcribe' && ' A transcription can take hours of CPU.'}
        </p>
        <button className="btn btn--primary" type="button" ref={confirmRef} disabled={busy} onClick={onConfirmRetry}>
          Confirm retry
        </button>{' '}
        <button
          className="btn"
          type="button"
          disabled={busy}
          onClick={() => {
            restoreFocus.current = true
            patch({ confirming: false })
          }}
        >
          Cancel
        </button>
      </div>
    ) : (
      <button
        className="btn"
        type="button"
        ref={retryRef}
        onClick={() => {
          onAction()
          patch({ confirming: true })
        }}
      >
        Retry
      </button>
    ))
  const cancelButtons =
    canCancel(j) &&
    (cancelling ? (
      <div className="ops__confirm">
        <p>
          Cancel all processing of {videoName}? This also cancels the video&apos;s other active jobs. Nothing is
          deleted.
          {j.kind === 'transcribe' && ' A running transcription starts over if retried.'}
        </p>
        <button
          className="btn btn--primary"
          type="button"
          ref={confirmCancelRef}
          disabled={cancelBusy}
          onClick={onConfirmCancel}
        >
          Confirm cancel
        </button>{' '}
        <button
          className="btn"
          type="button"
          disabled={cancelBusy}
          onClick={() => {
            restoreCancelFocus.current = true
            patch({ cancelling: false })
          }}
        >
          Keep processing
        </button>
      </div>
    ) : (
      <button
        className="btn"
        type="button"
        ref={cancelRef}
        onClick={() => {
          onAction()
          patch({ cancelling: true })
        }}
      >
        Cancel processing
      </button>
    ))
  const actions = (
    <>
      {retryButtons}
      {cancelButtons}
      <span aria-live="polite">{message}</span>
    </>
  )
  const lastError =
    collapsed === null ? null : (
      <>
        {expanded ? (
          <pre
            style={{
              whiteSpace: 'pre-wrap',
              overflowWrap: 'anywhere',
              maxWidth: '100%',
              overflow: 'auto',
            }}
          >
            {j.last_error}
          </pre>
        ) : (
          <span>{collapsed}</span>
        )}{' '}
        <button className="btn" type="button" aria-expanded={expanded} onClick={() => patch({ expanded: !expanded })}>
          {expanded ? 'Hide' : 'Show full error'}
        </button>
      </>
    )

  if (card) {
    const showActions = retryButtons !== false || cancelButtons !== false || message !== ''
    const facts: [string, ReactNode][] = [
      ['State', state],
      ...(showActions ? [['Actions', actions] as [string, ReactNode]] : []),
      ['Kind', j.kind],
      ...(hasProgress(j) ? [['Progress', progress] as [string, ReactNode]] : []),
      ['Attempts', j.attempts],
      ['Error class', errorClass],
      ['Time', time],
      ...(lastError !== null ? [['Last error', lastError] as [string, ReactNode]] : []),
    ]
    return (
      <li className="ops__job">
        <p className="ops__job-head">
          {videoLink} <span className="muted">Job #{j.id}</span>
        </p>
        <dl className="ops__facts">
          {facts.map(([label, value]) => (
            <div key={label} className="ops__fact">
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </li>
    )
  }

  return (
    <tr>
      <th scope="row">{j.id}</th>
      <td>{videoLink}</td>
      <td>{j.kind}</td>
      <td>{state}</td>
      <td>{progress}</td>
      <td>{j.attempts}</td>
      <td>{errorClass}</td>
      <td>{time}</td>
      <td>{actions}</td>
      <td>{lastError ?? '—'}</td>
    </tr>
  )
}
