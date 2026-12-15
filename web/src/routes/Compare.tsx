import { Fragment, useEffect, useId, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { AnalysisView } from '../components/AnalysisView'
import { ClaimItem, QuoteItem, TopicItem } from '../components/ClaimItem'
import { Player } from '../components/Player'
import { AnalysesApiError, useAnalyses, type AnalysisRun } from '../hooks/useAnalyses'
import { useVideo } from '../hooks/useVideo'
import {
  alignByWindow,
  countClaims,
  formatCost,
  formatCount,
  formatDuration,
  formatUtcMinutes,
  formatUtcSeconds,
  parseAnalysisParam,
  resolveSelection,
  selectionMatchesUrl,
} from '../lib/compare'
import { parseRoster } from '../lib/roster'
import { NARROW_LAYOUT_QUERY, useMediaQuery } from '../lib/useMediaQuery'
import { parseVideoId } from '../lib/videoId'

const NOT_FOUND_NOTICE = 'A requested analysis was not found for this video. Showing the default comparison.'

/** Marks the replaced history entry, so the notice outlives the URL rewrite. */
interface CompareState {
  unknownRequested: true
}

const label = (r: AnalysisRun) => `${r.model} · ${r.prompt_version}`

export function Compare() {
  const videoId = parseVideoId(useParams().videoId)
  if (videoId === null) return <NotFound />
  // Keyed by id so nothing from a previous video survives a navigation.
  return <ComparePage key={videoId} videoId={videoId} />
}

function NotFound() {
  useEffect(() => {
    document.title = 'Video not found'
  }, [])
  return (
    <section className="page">
      <h1>Video not found</h1>
      <p>
        <Link to="/" viewTransition>Back to Library</Link>
      </p>
    </section>
  )
}

function ComparePage({ videoId }: { videoId: string }) {
  const analyses = useAnalyses(videoId)
  const video = useVideo(videoId)
  const heading = video.data?.title || videoId

  useEffect(() => {
    document.title = `Compare: ${heading}`
  }, [heading])

  if (analyses.data === undefined) {
    if (analyses.isError) {
      if (analyses.error instanceof AnalysesApiError && analyses.error.status === 404) return <NotFound />
      return (
        <section className="page">
          <h1>{heading}</h1>
          <p className="alert alert--danger" role="alert">Could not load the analyses</p>
          <button
            className="btn"
            type="button"
            onClick={() => {
              void analyses.refetch()
            }}
          >
            Retry
          </button>
        </section>
      )
    }
    return (
      <section className="page">
        <h1>{heading}</h1>
        <p className="muted" role="status">Loading analyses…</p>
      </section>
    )
  }

  const { runs, total, capped } = analyses.data
  return (
    <article className="page compare">
      <h1>{heading}</h1>
      {runs.length === 0 ? (
        <>
          <p>This video has no analyses yet.</p>
          <p className="compare__links">
            <Link to={`/videos/${videoId}`} viewTransition>Video details</Link>
          </p>
        </>
      ) : (
        <>
          <p className="compare__links">
            <Link to={`/videos/${videoId}`} viewTransition>Video details</Link>
          </p>
          <Player videoId={videoId} title={heading === videoId ? undefined : heading} />
          {capped && <p className="alert">{`Showing the newest ${runs.length} of ${total} analyses`}</p>}
          <Comparison runs={runs} />
        </>
      )}
    </article>
  )
}

function Comparison({ runs }: { runs: AnalysisRun[] }) {
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const location = useLocation()
  const selection = resolveSelection(runs, params.getAll('a'), params.getAll('b'))
  const { a: idA, b: idB } = selection
  const matches = selectionMatchesUrl(params, idA, idB)

  const withSelection = (a: number | null, b: number | null) => {
    const next = new URLSearchParams(params)
    next.delete('a')
    next.delete('b')
    if (a !== null) next.set('a', String(a))
    if (b !== null) next.set('b', String(b))
    return next
  }

  // The URL always holds the actual selection, so copying it reproduces the
  // comparison. A rewrite replaces the entry: it is not a user's choice.
  const rewrite = !matches
  const unknownNow = selection.unknownRequested
  useEffect(() => {
    if (!rewrite) return
    const state: CompareState | null = unknownNow ? { unknownRequested: true } : null
    void navigate({ search: `?${withSelection(idA, idB).toString()}` }, { replace: true, state })
  })

  const choose = (a: number | null, b: number | null) => {
    setParams(withSelection(a, b), { preventScrollReset: true })
  }
  const pick = (side: 'a' | 'b', raw: string) => {
    const id = parseAnalysisParam([raw])
    if (id === null || !runs.some((r) => r.id === id)) return
    if (side === 'a') choose(id, idB)
    else choose(idA, id)
  }

  const showNotice = unknownNow || (location.state as Partial<CompareState> | null)?.unknownRequested === true
  const runA = runs.find((r) => r.id === idA)
  const runB = runs.find((r) => r.id === idB)
  if (runA === undefined) return null

  if (runB === undefined) {
    return (
      <>
        {showNotice && <p className="alert">{NOT_FOUND_NOTICE}</p>}
        <p className="alert">Only one analysis exists for this video, so there is nothing to compare yet.</p>
        <Picker name="Analysis A" runs={runs} value={runA.id} blocked={null} onChange={(raw) => pick('a', raw)} />
        <AnalysisView analysis={runA} />
      </>
    )
  }

  return (
    <>
      {showNotice && <p className="alert">{NOT_FOUND_NOTICE}</p>}
      <Notices a={runA} b={runB} />
      <div className="row">
        <Picker name="Analysis A" runs={runs} value={runA.id} blocked={runB.id} onChange={(raw) => pick('a', raw)} />{' '}
        <Picker name="Analysis B" runs={runs} value={runB.id} blocked={runA.id} onChange={(raw) => pick('b', raw)} />{' '}
        <button
          className="btn"
          type="button"
          onClick={() => {
            choose(runB.id, runA.id)
          }}
        >
          Swap A and B
        </button>
      </div>
      <Details a={runA} b={runB} />
      <SideBySide title="TL;DR" a={runA} b={runB}>
        {(run) => <p style={{ whiteSpace: 'pre-line' }}>{run.tldr}</p>}
      </SideBySide>
      <SideBySide title="Speakers" a={runA} b={runB}>
        {(run) => {
          const roster = parseRoster(run.speaker_roster)
          if (roster.length === 0) return <p>No roster</p>
          return (
            <ul>
              {roster.map((s, i) => (
                <li key={i}>
                  {s.name}
                  {s.role !== null && ` (${s.role})`}
                </li>
              ))}
            </ul>
          )
        }}
      </SideBySide>
      <SideBySide title="Topics" a={runA} b={runB}>
        {(run) =>
          run.topics.length === 0 ? (
            <p>No topics extracted.</p>
          ) : (
            <ol>
              {[...run.topics]
                .sort((x, y) => x.seq - y.seq)
                .map((t, i) => (
                  <TopicItem key={i} topic={t} />
                ))}
            </ol>
          )
        }
      </SideBySide>
      <Aligned title="Claims" noun="claims" a={runA} b={runB} itemsA={runA.claims} itemsB={runB.claims}>
        {(c) => <ClaimItem claim={c} />}
      </Aligned>
      <Aligned title="Quotes" noun="quotes" a={runA} b={runB} itemsA={runA.quotes} itemsB={runB.quotes}>
        {(q) => <QuoteItem quote={q} />}
      </Aligned>
    </>
  )
}

function Picker({
  name,
  runs,
  value,
  blocked,
  onChange,
}: {
  name: string
  runs: AnalysisRun[]
  value: number
  blocked: number | null
  onChange: (raw: string) => void
}) {
  const id = useId()
  return (
    <div className="field">
      <label htmlFor={id}>{name}</label>
      <select
        className="input"
        id={id}
        value={String(value)}
        onChange={(e) => {
          onChange(e.target.value)
        }}
      >
        {runs.map((r) => (
          <option key={r.id} value={String(r.id)} disabled={r.id === blocked}>
            {`${r.model} · ${r.prompt_version} · ${formatUtcMinutes(r.created_at)} · ${r.transcript_source} · #${r.id}`}
          </option>
        ))}
      </select>
    </div>
  )
}

function Notices({ a, b }: { a: AnalysisRun; b: AnalysisRun }) {
  return (
    <>
      {a.transcript_id !== b.transcript_id && (
        <p className="alert">
          {`These runs used different transcripts (${a.transcript_source} vs ${b.transcript_source}), so differences may come from the transcript rather than the model or prompt.`}
        </p>
      )}
      {a.chunk_strategy !== b.chunk_strategy && (
        <p className="alert">
          {`These runs used different chunk strategies (${a.chunk_strategy} vs ${b.chunk_strategy}), so differences may come from how the transcript was split.`}
        </p>
      )}
      {a.model === b.model && a.prompt_version === b.prompt_version && (
        <p className="alert">Same model and prompt version: differences show run-to-run variation.</p>
      )}
    </>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children}
    </section>
  )
}

function Heads({ a, b, first }: { a: AnalysisRun; b: AnalysisRun; first?: string }) {
  return (
    <thead>
      <tr>
        {first !== undefined && <th scope="col">{first}</th>}
        <th scope="col">{`Analysis A (${label(a)})`}</th>
        <th scope="col">{`Analysis B (${label(b)})`}</th>
      </tr>
    </thead>
  )
}

/**
 * Below 640 px (NARROW_LAYOUT_QUERY, #466) the comparison tables are stacked blocks, so
 * B is on screen without sideways scroll: per row, A's cell over B's, each under its
 * run's header text. No matchMedia (jsdom) means the table.
 */
function useWideTables(): boolean {
  return useMediaQuery(NARROW_LAYOUT_QUERY, true)
}

/** A over B, each under the same words as the wide table's column headers. */
function Stack({ a, b, cellA, cellB }: { a: AnalysisRun; b: AnalysisRun; cellA: ReactNode; cellB: ReactNode }) {
  return (
    <dl className="compare__facts">
      <div className="compare__fact">
        <dt>{`Analysis A (${label(a)})`}</dt>
        <dd>{cellA}</dd>
      </div>
      <div className="compare__fact">
        <dt>{`Analysis B (${label(b)})`}</dt>
        <dd>{cellB}</dd>
      </div>
    </dl>
  )
}

/** The narrow region: the table's label, no tabIndex (nothing scrolls). */
function CardRegion({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div role="region" aria-label={name}>
      {children}
    </div>
  )
}

/** One row, A's cell before B's. Not aligned: each side is its own list. */
function SideBySide({
  title,
  a,
  b,
  children,
}: {
  title: string
  a: AnalysisRun
  b: AnalysisRun
  children: (run: AnalysisRun) => ReactNode
}) {
  const wide = useWideTables()
  if (!wide) {
    return (
      <Section title={title}>
        <CardRegion name={`${title} comparison`}>
          <Stack a={a} b={b} cellA={children(a)} cellB={children(b)} />
        </CardRegion>
      </Section>
    )
  }
  return (
    <Section title={title}>
      <div className="table-scroll" role="region" aria-label={`${title} comparison`} tabIndex={0}>
        <table className="table">
          <Heads a={a} b={b} />
          <tbody>
            <tr>
              <td>{children(a)}</td>
              <td>{children(b)}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </Section>
  )
}

function Aligned<T extends { start_sec: number | null }>({
  title,
  noun,
  a,
  b,
  itemsA,
  itemsB,
  children,
}: {
  title: string
  noun: string
  a: AnalysisRun
  b: AnalysisRun
  itemsA: T[]
  itemsB: T[]
  children: (item: T) => ReactNode
}) {
  const wide = useWideTables()
  const rows = alignByWindow(itemsA, itemsB)
  const cell = (items: T[]) =>
    items.length === 0 ? (
      `No ${noun} in this window`
    ) : (
      <ul>
        {items.map((item, i) => (
          <Fragment key={i}>{children(item)}</Fragment>
        ))}
      </ul>
    )
  return (
    <Section title={title}>
      {rows.length === 0 ? (
        <p>{`No ${noun} extracted in either analysis.`}</p>
      ) : !wide ? (
        <CardRegion name={`${title} comparison`}>
          <ul className="compare__cards">
            {rows.map((row) => (
              <li key={row.window ?? 'none'} className="compare__card">
                <p className="compare__head">{row.label}</p>
                <Stack a={a} b={b} cellA={cell(row.a)} cellB={cell(row.b)} />
              </li>
            ))}
          </ul>
        </CardRegion>
      ) : (
        <div className="table-scroll" role="region" aria-label={`${title} comparison`} tabIndex={0}>
          <table className="table">
            <Heads a={a} b={b} first="Time window" />
            <tbody>
              {rows.map((row) => (
                <tr key={row.window ?? 'none'}>
                  <th scope="row">{row.label}</th>
                  <td>{cell(row.a)}</td>
                  <td>{cell(row.b)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  )
}

function Details({ a, b }: { a: AnalysisRun; b: AnalysisRun }) {
  const ca = countClaims(a.claims)
  const cb = countClaims(b.claims)
  const n = (x: number) => String(x)
  const rows: [string, string, string][] = [
    ['model', a.model, b.model],
    ['prompt_version', a.prompt_version, b.prompt_version],
    ['chunk_strategy', a.chunk_strategy, b.chunk_strategy],
    ['transcript_source', a.transcript_source, b.transcript_source],
    ['created_at', formatUtcSeconds(a.created_at), formatUtcSeconds(b.created_at)],
    ['input_tokens', n(a.input_tokens), n(b.input_tokens)],
    ['output_tokens', n(a.output_tokens), n(b.output_tokens)],
    ['cache_read_tokens', formatCount(a.cache_read_tokens), formatCount(b.cache_read_tokens)],
    ['cache_write_tokens', formatCount(a.cache_write_tokens), formatCount(b.cache_write_tokens)],
    ['calls', formatCount(a.calls), formatCount(b.calls)],
    ['cost_usd', formatCost(a.cost_usd), formatCost(b.cost_usd)],
    ['duration_ms', formatDuration(a.duration_ms), formatDuration(b.duration_ms)],
    ['claim count', n(a.claims.length), n(b.claims.length)],
    ['quote count', n(a.quotes.length), n(b.quotes.length)],
    ['topic count', n(a.topics.length), n(b.topics.length)],
    ['claims with speaker unknown', n(ca.unknownSpeaker), n(cb.unknownSpeaker)],
    ['claims, confidence high', n(ca.high), n(cb.high)],
    ['claims, confidence medium', n(ca.medium), n(cb.medium)],
    ['claims, confidence low', n(ca.low), n(cb.low)],
    ['claims, confidence not given', n(ca.notGiven), n(cb.notGiven)],
  ]
  const wide = useWideTables()
  if (!wide) {
    return (
      <Section title="Run details">
        <CardRegion name="Run details table">
          <ul className="compare__cards">
            {rows.map(([field, va, vb]) => (
              <li key={field} className="compare__card">
                <p className="compare__head">
                  {field}
                  {va !== vb && <> (differs)</>}
                </p>
                <Stack a={a} b={b} cellA={va} cellB={vb} />
              </li>
            ))}
          </ul>
        </CardRegion>
      </Section>
    )
  }
  return (
    <Section title="Run details">
      <div className="table-scroll" role="region" aria-label="Run details table" tabIndex={0}>
        <table className="table">
          <Heads a={a} b={b} first="Field" />
          <tbody>
            {rows.map(([field, va, vb]) => (
              <tr key={field}>
                <th scope="row">
                  {field}
                  {va !== vb && <> (differs)</>}
                </th>
                <td>{va}</td>
                <td>{vb}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  )
}
