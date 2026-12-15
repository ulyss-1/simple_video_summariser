import { describe, expect, it } from 'vitest'
import { MAX_CHANNELS } from './library'
import {
  buildSearchRequest,
  excerptFragments,
  isSearchPage,
  MAX_PAGE,
  nextEnabled,
  offsetForPage,
  parseSearchParams,
  searchChannelHref,
  searchHref,
  searchQuery,
  validateQuery,
} from './search'

describe('validateQuery', () => {
  it('trims and accepts an ordinary query', () => {
    expect(validateQuery('  cats and dogs \n')).toEqual({ ok: true, q: 'cats and dogs' })
  })

  it.each(['', '   ', '\t\n '])('treats %j as empty', (raw) => {
    expect(validateQuery(raw)).toEqual({ ok: false, reason: 'empty' })
  })

  it('counts 200 ASCII characters as valid and 201 as too long', () => {
    expect(validateQuery('a'.repeat(200)).ok).toBe(true)
    expect(validateQuery('a'.repeat(201))).toEqual({ ok: false, reason: 'too_long' })
  })

  it('counts code points, not UTF-16 units: 200 emoji pass, 201 do not', () => {
    const emoji = '\u{1F600}'
    expect(emoji.length).toBe(2)
    expect(validateQuery(emoji.repeat(200)).ok).toBe(true)
    expect(validateQuery(emoji.repeat(201))).toEqual({ ok: false, reason: 'too_long' })
  })

  it('applies the length limit after trimming', () => {
    expect(validateQuery(` ${'a'.repeat(200)} `).ok).toBe(true)
  })

  it('rejects a NUL anywhere but leaves other control characters to the server', () => {
    expect(validateQuery('a\u0000b')).toEqual({ ok: false, reason: 'nul' })
    expect(validateQuery('\u0000')).toEqual({ ok: false, reason: 'nul' })
    expect(validateQuery('a\u0001b')).toEqual({ ok: true, q: 'a\u0001b' })
  })

  it.each(['the', '-dogs', 'and of'])('sends %j unchanged (server decides it is empty)', (raw) => {
    expect(validateQuery(raw)).toEqual({ ok: true, q: raw })
  })
})

describe('page maths', () => {
  it('computes the offset from the page', () => {
    expect(offsetForPage(1)).toBe(0)
    expect(offsetForPage(2)).toBe(20)
    expect(offsetForPage(51)).toBe(1000)
    expect(MAX_PAGE).toBe(51)
  })

  it('enables Next only when the server has more and the next offset is within the cap', () => {
    expect(nextEnabled(1, true)).toBe(true)
    expect(nextEnabled(1, false)).toBe(false)
    expect(nextEnabled(50, true)).toBe(true)
    expect(nextEnabled(51, true)).toBe(false)
  })
})

describe('parseSearchParams', () => {
  const parse = (s: string) => parseSearchParams(new URLSearchParams(s))

  it('is idle without q, and needs no correction', () => {
    expect(parse('')).toEqual({ q: null, page: 1, channels: [], corrected: null })
  })

  it.each(['q=', 'q=%20%20', 'q=%09'])('drops an empty or blank q in %s', (s) => {
    const r = parse(s)
    expect(r.q).toBeNull()
    expect(r.corrected?.has('q')).toBe(false)
  })

  it('reads a valid q and page', () => {
    expect(parse('q=cats&page=3')).toEqual({ q: 'cats', page: 3, channels: [], corrected: null })
  })

  it('trims q and asks for the URL to be corrected', () => {
    const r = parse('q=%20cats%20')
    expect(r.q).toBe('cats')
    expect(r.corrected?.get('q')).toBe('cats')
  })

  it('drops an over-long q, a NUL q, and corrects the URL', () => {
    for (const s of [`q=${'a'.repeat(201)}`, 'q=a%00b']) {
      const r = parse(s)
      expect(r.q).toBeNull()
      expect(r.corrected?.has('q')).toBe(false)
    }
  })

  it('accepts page 51 and rejects page 52', () => {
    expect(parse('q=a&page=51')).toMatchObject({ page: 51, corrected: null })
    const r = parse('q=a&page=52')
    expect(r.page).toBe(1)
    expect(r.corrected?.has('page')).toBe(false)
  })

  it.each(['0', '-1', '1.5', 'abc', '1e3', '', '99999999999999999999', '+2', ' 2', '02', '0x10'])(
    'falls back to page 1 for page=%j',
    (p) => {
      const r = parse(`q=a&page=${encodeURIComponent(p)}`)
      expect(r.page).toBe(1)
      expect(r.corrected?.has('page')).toBe(false)
      expect(r.corrected?.get('q')).toBe('a')
    },
  )

  it('keeps unknown parameters out of the result and leaves them in the corrected URL untouched', () => {
    const r = parse('q=a&page=zzz&evil=MARKER')
    expect(r).not.toHaveProperty('evil')
    expect(r.corrected?.get('evil')).toBe('MARKER')
  })

  it('does not throw on a malformed percent-encoding', () => {
    const r = parse('q=%E0%A4%A')
    expect(() => r).not.toThrow()
    expect(typeof r.q === 'string' || r.q === null).toBe(true)
  })

  it('uses the first q when several are given', () => {
    expect(parse('q=one&q=two').q).toBe('one')
  })

  it('rewrites a duplicated q to a single q in the corrected URL', () => {
    expect(parse('q=one&q=two').corrected?.getAll('q')).toEqual(['one'])
  })
})

const A = 'UC' + 'a'.repeat(22)
const B = 'UC' + 'b'.repeat(22)

describe('parseSearchParams channels (#467)', () => {
  const parse = (s: string) => parseSearchParams(new URLSearchParams(s))

  it('reads repeated channels in URL order and needs no correction', () => {
    expect(parse(`q=x&channel=${B}&channel=${A}&page=2`)).toEqual({
      q: 'x',
      page: 2,
      channels: [B, A],
      corrected: null,
    })
  })

  it.each([
    ['malformed', 'channel=nope'],
    ['empty', 'channel='],
    ['lower-case', `channel=uc${'a'.repeat(22)}`],
    ['23 characters', `channel=UC${'a'.repeat(23)}`],
    ['duplicate', `channel=${A}&channel=${A}`],
    ['one bad of two', `channel=${A}&channel=bad`],
  ])('drops the whole channel key for a %s value and keeps q and page', (_name, s) => {
    const r = parse(`q=x&page=2&${s}`)
    expect(r.channels).toEqual([])
    expect(r.q).toBe('x')
    expect(r.page).toBe(2)
    expect(r.corrected?.has('channel')).toBe(false)
    expect(r.corrected?.get('q')).toBe('x')
    expect(r.corrected?.get('page')).toBe('2')
  })

  it('accepts exactly MAX_CHANNELS and drops one more', () => {
    const ids = (n: number) =>
      Array.from({ length: n }, (_, i) => `channel=UC${String(i).padStart(22, '0')}`).join('&')
    expect(parse(ids(MAX_CHANNELS)).channels).toHaveLength(MAX_CHANNELS)
    const over = parse(ids(MAX_CHANNELS + 1))
    expect(over.channels).toEqual([])
    expect(over.corrected?.has('channel')).toBe(false)
  })

  it('writes q, then each channel, then page, and no page 1', () => {
    expect(searchHref('x', 1, [A, B])).toBe(`q=x&channel=${A}&channel=${B}`)
    expect(searchHref('x', 3, [A])).toBe(`q=x&channel=${A}&page=3`)
    expect(searchHref(null, 3, [A])).toBe(`channel=${A}`)
    expect(searchHref(null, 1)).toBe('')
  })

  it('builds the query-less Search URL for a channel set (#478)', () => {
    expect(searchChannelHref([A])).toBe(`/search?channel=${A}`)
    expect(searchChannelHref([B, A])).toBe(`/search?channel=${B}&channel=${A}`)
    expect(searchChannelHref([])).toBe('/search')
  })

  it('sends channel as repeated keys, not brackets or commas', () => {
    expect(searchQuery('x', 1, [A, B]).channel).toEqual([A, B])
    expect(searchQuery('x', 1)).not.toHaveProperty('channel')
    const p = buildSearchRequest('x', 1, [A, B])
    expect(p.getAll('channel')).toEqual([A, B])
    expect(p.toString()).toBe(`q=x&limit=20&offset=0&channel=${A}&channel=${B}`)
  })
})

describe('request and URL construction', () => {
  it('builds the API query only through URLSearchParams, fixed limit', () => {
    const p = buildSearchRequest('a&limit=50#x', 3)
    expect(p.get('q')).toBe('a&limit=50#x')
    expect(p.get('limit')).toBe('20')
    expect(p.get('offset')).toBe('40')
    expect([...p.keys()].sort()).toEqual(['limit', 'offset', 'q'])
    expect(p.toString()).not.toContain('#')
  })

  it('builds the view URL, omitting page 1', () => {
    expect(searchHref('a b&c', 1)).toBe('q=a+b%26c')
    expect(searchHref('a', 2)).toBe('q=a&page=2')
  })
})

describe('excerptFragments', () => {
  const spans = [
    { text: 'the ', match: false },
    { text: 'zebra', match: true },
    { text: ' ran', match: false },
  ]

  it('keeps spans in order with whitespace intact, and the start', () => {
    expect(excerptFragments([{ spans, start_sec: 12.5 }])).toEqual([{ spans, startSec: 12.5 }])
  })

  it('drops empty spans and excerpts with no text left', () => {
    expect(
      excerptFragments([
        { spans: [{ text: '', match: true }], start_sec: 1 },
        { spans: [], start_sec: 2 },
        {
          spans: [
            { text: '', match: false },
            { text: 'x', match: true },
          ],
          start_sec: null,
        },
      ]),
    ).toEqual([{ spans: [{ text: 'x', match: true }], startSec: null }])
  })

  it('keeps 0 and treats a negative or non-finite start as absent', () => {
    const starts = [0, -1, Number.NaN, Number.POSITIVE_INFINITY, null]
    expect(
      excerptFragments(starts.map((start_sec) => ({ spans, start_sec }))).map((e) => e.startSec),
    ).toEqual([0, null, null, null, null])
  })

  it('returns nothing for no excerpts', () => {
    expect(excerptFragments([])).toEqual([])
  })
})

describe('isSearchPage', () => {
  const ok = {
    results: [
      {
        video_id: 'abcdefghijk',
        title: null,
        channel_id: null,
        channel_title: null,
        published_at: null,
        duration_sec: null,
        unavailable: null,
        transcript_source: 'whisper',
        matched_in: ['title', 'transcript'],
        channel_match: null,
        channel_handle_match: null,
        excerpts: [{ spans: [{ text: 'a', match: true }], start_sec: 3 }],
      },
    ],
    limit: 20,
    offset: 0,
    has_more: false,
  }

  it('accepts a well-formed page', () => {
    expect(isSearchPage(ok)).toBe(true)
    expect(isSearchPage({ ...ok, results: [] })).toBe(true)
  })

  it('accepts a channel hit: the channel value and a span list', () => {
    const channel = {
      ...ok.results[0],
      matched_in: ['channel'],
      channel_match: [{ text: 'Acme', match: true }, { text: ' Labs', match: false }],
    }
    expect(isSearchPage({ ...ok, results: [channel] })).toBe(true)
  })

  it('accepts a handle hit: a span list, and null when the handle did not match', () => {
    const handle = {
      ...ok.results[0],
      matched_in: ['channel'],
      channel_handle_match: [{ text: '@', match: false }, { text: 'Acme', match: true }],
    }
    expect(isSearchPage({ ...ok, results: [handle] })).toBe(true)
  })

  it.each([
    ['null', null],
    ['string', 'x'],
    ['array', []],
    ['no results', { ...ok, results: undefined }],
    ['results not array', { ...ok, results: {} }],
    ['has_more string', { ...ok, has_more: 'no' }],
    ['offset missing', { ...ok, offset: undefined }],
    ['result null', { ...ok, results: [null] }],
    ['video_id number', { ...ok, results: [{ ...ok.results[0], video_id: 5 }] }],
    ['title number', { ...ok, results: [{ ...ok.results[0], title: 5 }] }],
    ['matched_in missing', { ...ok, results: [{ ...ok.results[0], matched_in: undefined }] }],
    ['matched_in unknown value', { ...ok, results: [{ ...ok.results[0], matched_in: ['description'] }] }],
    ['channel_match missing', { ...ok, results: [{ ...ok.results[0], channel_match: undefined }] }],
    ['channel_match not an array', { ...ok, results: [{ ...ok.results[0], channel_match: 'Acme' }] }],
    ['channel_match span malformed', { ...ok, results: [{ ...ok.results[0], channel_match: [{ text: 1, match: true }] }] }],
    ['channel_handle_match missing', { ...ok, results: [{ ...ok.results[0], channel_handle_match: undefined }] }],
    ['channel_handle_match not an array', { ...ok, results: [{ ...ok.results[0], channel_handle_match: '@a' }] }],
    ['channel_handle_match span malformed', { ...ok, results: [{ ...ok.results[0], channel_handle_match: [{ text: 1, match: true }] }] }],
    ['excerpts missing', { ...ok, results: [{ ...ok.results[0], excerpts: undefined }] }],
    ['excerpt not an object', { ...ok, results: [{ ...ok.results[0], excerpts: ['x'] }] }],
    ['start_sec a string', { ...ok, results: [{ ...ok.results[0], excerpts: [{ spans: [], start_sec: '1' }] }] }],
    ['start_sec missing', { ...ok, results: [{ ...ok.results[0], excerpts: [{ spans: [] }] }] }],
    ['span text number', { ...ok, results: [{ ...ok.results[0], excerpts: [{ spans: [{ text: 1, match: true }], start_sec: null }] }] }],
    ['span match string', { ...ok, results: [{ ...ok.results[0], excerpts: [{ spans: [{ text: 'a', match: 'y' }], start_sec: null }] }] }],
  ])('rejects %s', (_name, body) => {
    expect(isSearchPage(body)).toBe(false)
  })
})
