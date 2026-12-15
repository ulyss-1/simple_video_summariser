# Design System

**Status:** design direction chosen (#124). The visual direction is **C: Hybrid**
(modern, purple accents, soft rounded corners, balanced spacing). This document
records what the code does today (audited 2026-10-11), the conventions every
view already follows, the design tokens decided in #124 (§11), and the
constraints that whoever styles the app must respect.

**Styling is unblocked.** Views may now use the tokens in §11. Styling work on
#120 Library, #130 Transcript, #131 Search, #132 Ops can proceed. Use the
tokens as-is; do not invent new colours, spacing or typography without asking.

---

## 1. Ground rules for UI work

1. **Style views through the shared stylesheet.** Visual styling lives in
   `web/index.css` (imported by `main.tsx`) and is applied with class names.
   No per-view stylesheet, and `style={{...}}` only for the layout-safety
   cases listed in §3.
2. **Use the §11 tokens, do not invent values.** Colour, font, spacing and
   radius come from the CSS custom properties in `index.css` (`var(--...)`).
   A genuinely missing token is added to both `index.css` and §11.
3. **Do not add a CSS framework, component library, icon set or font
   package** without asking the owner (AGENTS.md -> Rules). Tailwind,
   shadcn, MUI and so on are all new npm dependencies. Vite can import plain
   `.css` files without any new dependency.
4. **Keep the semantics.** Tests find elements by role, label and text
   (`getByRole('button', { name: 'Retry' })`, `getByRole('navigation', { name: 'Pagination' })`).
   Styling must not replace a `<table>`, `<label>`, `<nav>`, `role` or
   `aria-live` region. Every pattern in §6 and §7 must survive styling.
5. **Everything from the API is a React text child.** No
   `dangerouslySetInnerHTML`, `innerHTML` or `insertAdjacentHTML`. Source-scan
   tests enforce this (`routes/*.source.test.ts`).

---

## 2. Inventory: what styling exists today

| Where | What | Status |
|---|---|---|
| `web/` | Tailwind config, PostCSS config, `*.css`, CSS modules, CSS-in-JS | **None.** No `tailwind.config.*`, no `index.css`, no styling dependency in `package.json` |
| `web/index.html` | `<style>`, font links, `color-scheme` meta, theme-color | **None.** Only `charset`, `viewport` (`width=device-width, initial-scale=1.0`) and `<title>ytdigest</title>` |
| `web/src/**/*.tsx` | `className` | 4 class names, **no CSS behind any of them** (§3) |
| `web/src/**/*.tsx` | inline `style` | 4 occurrences, all layout safety (§3) |
| `services/api/templates/analysis.html` | One inline `<style>` | **The only real visual styling in the repo**: the server-rendered printable page (§4) |
| ESLint / Stylelint | design-related lint rules | **None.** No ESLint or Stylelint config exists; `tsc --noEmit` is the only static check |
| Design tokens / CSS custom properties | `--*` variables | **None** |
| Dark mode | `prefers-color-scheme`, theme toggle | **None** (§5) |

So the SPA renders with the browser's user-agent stylesheet: default serif
font (Times New Roman in most browsers) at 16px, black text on white, blue and
purple underlined links, native form controls, UA margins on headings,
paragraphs and lists, and no table borders.

---

## 3. Inline styles and class hooks in the SPA

### Inline styles (layout-safety only)

Each one stops content from breaking the layout, not decoration. Keep them,
or move them into the stylesheet unchanged.

| File | Element | Style | Why |
|---|---|---|---|
| `components/AnalysisView.tsx` | TL;DR `<p>` | `whiteSpace: 'pre-line'` | TL;DR text carries line breaks from the LLM |
| `routes/Compare.tsx` | TL;DR `<p>` in each column | `whiteSpace: 'pre-line'` | Same, in the side-by-side view |
| `components/Player.tsx` | YouTube `<iframe>` | `width: '100%', aspectRatio: '16 / 9'` | Fluid embed at the video's aspect ratio |
| `routes/Ops.tsx` | expanded `last_error` `<pre>` | `whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxWidth: '100%', overflow: 'auto'` | 8 KiB tracebacks with long tokens must not widen the table |
| `components/JobProgress.tsx` | the visually hidden `<span aria-live="polite">` | `position: 'absolute', width: '1px', height: '1px', overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap'` | The standard screen-reader-only clip: the visible percent and ETA change every poll, only this copy is announced, at most once a minute |

Inline styles are allowed by the production CSP (`style-src 'self' 'unsafe-inline'`).

### Class names (hooks with no CSS yet)

| Class | Element | File |
|---|---|---|
| `player` | wrapper `<div>` of the embed | `components/Player.tsx` |
| `player player--error` | wrapper when the video cannot play ("Video unavailable", or "This video cannot be played here." + "Watch on YouTube") | `components/Player.tsx` |
| `timestamp` | the seek `<button>` | `components/Timestamp.tsx` |
| `speaker` | speaker label `<span>` in a transcript segment | `routes/Transcript.tsx` |

The `player--error` modifier shows a BEM-style naming habit
(`block--modifier`). It is the only precedent; the CSS approach was decided in #124 (§11: one
global stylesheet).

---

## 4. The printable page: the only palette and type in use

`GET /api/videos/{id}/render` (`services/api/render.py`, template
`services/api/templates/analysis.html`) is a self-contained HTML page with one
inline `<style>`, no script and no external resources. The SPA links to it as
"Printable version" from the video detail view. It is the only place in the
repo with chosen colours and type. It is **not** the SPA design system, but
it seeded nothing: #124 chose its own tokens (§11).

### Colours

| Use | Value | Contrast on `#fff` |
|---|---|---|
| Body text | `#1a1a1a` | 17.4:1 |
| Background | `#fff` | — |
| Secondary text (`.meta`, `.empty`, `.who`, `.confidence`, footer) | `#555` | 7.46:1 (AA and AAA) |
| Links | `#0b57d0` | 6.39:1 (AA) |
| Rules (`h2` underline, footer top border) | `#ccc` | 1.61:1 (decorative only, carries no meaning) |

In print (`@media print`), links take the text colour and lose their underline.

### Type

| Element | Size | Other |
|---|---|---|
| `body` | browser default (16px) | `font-family: system-ui, sans-serif; line-height: 1.5` |
| `h1` | `1.6rem` | margin `0 0 0.25rem` |
| `h2` | `1.2rem` | margin `1.5rem 0 0.5rem`, `border-bottom: 1px solid #ccc` |
| `.who`, `.confidence` | `0.9rem` | `#555` |
| `footer` | `0.85rem` | `#555`, `margin-top: 2rem`, `padding-top: 0.5rem`, top border |
| `.empty` | inherited | `#555`, italic |

### Layout

- Single column: `max-width: 48rem; margin: 0 auto; padding: 1rem`
- Lists: `padding-left: 1.25rem; margin: 0`; items `margin: 0 0 0.5rem`
- `.sub` (secondary line under an item): `margin: 0.1rem 0 0`
- Units are `rem` throughout, no `px` font sizes

---

## 5. Colour, typography, spacing and dark mode in the SPA

- **Colour:** none set. UA defaults only. No meaning is carried by colour
  anywhere: statuses, errors, matches and states are all text (§8).
- **Typography:** none set. The UA serif font, default sizes. The heading
  hierarchy is the one thing that is fixed (§7.1).
- **Spacing:** none set. Inline items are separated by literal spaces
  (`{' '}`) and the ` · ` separator (§7.10), not by margin or gap. There is no
  grid, flex or gap anywhere in the SPA.
- **Layout:** normal document flow. The only sized element is the player
  (100% wide, 16:9). There is no max width, so lines run the full window width.
- **Responsive:** no CSS width media queries. Every table of the SPA has a narrow layout: Ops jobs (below 1152 px), and,
  below 640 px, Recently deleted, the Ops queue depth, Ops channels needing attention, Compare, the Library, the channel
  catalog and the playlist import (#466). Re-measured in #466 item 7: no table region scrolls sideways at 360 or 320 px,
  or, for realistic titles, at 1024 px (Ops jobs excepted, #465; see the known limits below). Recently deleted and the Ops queue depth (#466) are lists of cards below 640 px, chosen by
  `useMediaQuery(NARROW_LAYOUT_QUERY, true)` with `NARROW_LAYOUT_QUERY = '(min-width: 640px)'` exported
  from `lib/useMediaQuery.ts`, the one place that literal is written (a source-scan test pins it; the
  other tables of #466 import it as they get their cards; the queue depth has one card per kind, a heading and a `<dl>` pending, running, done, dead, so `dead` is on screen at 360 and 320 px; its region keeps the label "Queue depth by kind" and loses `tabIndex` because nothing scrolls). Ops jobs (#462, #465): below 1152 px it is a list of cards, chosen in JavaScript by
  `useMediaQuery(WIDE_QUERY, true)` with `WIDE_QUERY = '(min-width: 1152px)'` exported from
  `lib/ops.ts` (`lib/useMediaQuery.ts`, `window.matchMedia` through `useSyncExternalStore`;
  without `matchMedia` it returns the table, as in jsdom). 1152 px is `--content-width`
  (72rem), the width where the page column stops growing; the query string is the single
  literal, there is no CSS media query. Compare (#466 item 3) uses the 640 px switch too: below it each table of the
  page is a stack, per row a `<li>` headed by the time window or field name, then a `<dl>` with A's cell over B's under
  the wide header text (`Analysis A (<label>)`, `Analysis B (<label>)`), so B and its Seek buttons are on screen; the
  TL;DR, Speakers and Topics tables become one such `<dl>`; the regions keep their labels and lose `tabIndex`.
  Library (#466 item 4) uses the 640 px switch as well: below it each video is a card (the select box and the title link
  as the heading line, then a `<dl>` Channel, Published, Status, Transcript), the four sort buttons sit in a
  `role="group" aria-label="Sort"` above the list, and the region keeps its label "Videos" and loses `tabIndex`; the table
  cells are tuned so it fits 640 px.
  The channel catalog and the playlist import (#466 item 5) use it too: below 640 px each row is a card (the select box and
  the title link as the heading line, then a `<dl>` Description, Published, Status for the catalog and Status alone for the
  playlist), in the same labelled regions "Channel uploads" and "Playlist videos", which lose `tabIndex` in cards and gain
  `role="region"`, the label and `tabIndex={0}` on the wide table's wrapper (they had none, so a keyboard could not scroll
  them). Ops channels needing attention (#466 item 6) is the last of them: below 640 px one card per channel (the title, or the channel ID,
  as the heading line, then a `<dl>` Conditions, Detected and, for a feed gap, Guidance), in the region "Channels needing attention table",
  which has `tabIndex={0}` on the table and none on the cards. Words wrap between words; only the `POST /api/channels/{id}/backfill`
  line may break anywhere, and a timestamp stays on one line.
  Known limits of the table side (#466 item 7, measured at 640 px, the narrowest width where the tables are used): Compare's
  tables sit at their `min-width` (36rem) in a 576 px region, so they have no slack there; the Library table scrolls inside
  its region by 29 to 35 px at exactly 640 px when a row has a failed status with the longest `error_class`
  (`LLM_INVALID_OUTPUT`), because its Channel and Status columns break between words only; the scroll is gone from about 700 px.
  Neither is a phone width, and the region is labelled and has `tabIndex={0}`, so a keyboard can scroll it.
  An unbroken very long title (60 characters with no spaces) still makes the wide catalog and playlist tables scroll
  their region: catalog 402 px at 640, 274 at 768, 18 at 1024, 0 at 1280; playlist import 190 / 62 / 0 / 0 at 640 / 768 / 1024 / 1280.
  The cards below 640 px wrap it, and realistic titles never scroll those tables from 768 px up (follow-up of #466).
  The scrolling option lists of the filter panels (`ChannelCheckboxes`) are lists, not tables, and scroll vertically only.
- **Dark mode:** none at the time of this audit; since #211 the SPA is light + dark (§11). The printable page hard-codes
  `background: #fff`.

---

## 6. Components

### Shared components (`web/src/components/`)

| Component | What it renders | Rules |
|---|---|---|
| `Timestamp` | `<button type="button" class="timestamp" aria-label="Seek to M:SS"><time datetime="PT…">M:SS</time></button>` inside a `PlayerProvider`; a bare `<time>` outside one; nothing for a null, negative or non-finite time | **The only seek path in the app.** Only this file may call `seekTo(` (enforced by `components/sourceScan.test.ts`). Format is `M:SS` under an hour and `H:MM:SS` from one hour, matching the server's `format_timestamp` |
| `Player` | `<div class="player"><iframe …></div>`; error states in `player--error` | The only YouTube integration. Only `components/Player.tsx` and `components/player/` may mention `youtube-nocookie.com` or `postMessage` (source scan). iframe `title` is `Video: {title}` or `YouTube video player`. If the embed fails, a seek opens `youtube.com/watch` in a new tab |
| `PlayerProvider` / `usePlayer()` | context only | One provider per page that has a player. `usePlayer()` returns `null` outside one, and callers fall back instead of throwing |
| `AnalysisView` | TL;DR, Speakers, Topics, Claims, Quotes sections, then a `<footer>` with model, prompt version and `<time>` | Used by VideoDetail and by Compare's one-run fallback. Empty sections say "No topics extracted." (and similar), they are never omitted, except Speakers, which is omitted when the roster is empty |
| `AnalysisEstimate` | `<section aria-labelledby>` (the exported `Section`) `Estimated analysis cost` with a `<ul>` of one `<li>` per model | Video page only (#153). Takes the `useAnalysisEstimate` query; renders the API's typed `state` and computes no price. Copy and states in 7.7 "Estimated analysis cost on the video page" |
| `ChannelCheckboxes` | `<fieldset class="filter-group"><legend>Channels</legend>` with a `Loading channels…` status, a `Could not load channels` alert, a scrolling `filter-options--scroll` list of checkbox rows (IDs the list does not know first, ticked) and the `At most N channels` cap line | Used by the Library's Filter panel and the Search channel picker (#479). Holds no state: the caller passes the ticked IDs and gets the toggled ID back; `maxChannels` is injectable; `emptyText` (Search: `No channels yet`) is optional. Fetches through `useChannels` (shared `['channels']` cache). The open/close helper for both panels is the `useDisclosure` hook (`hooks/useDisclosure.ts`, 7.8) |
| `ClaimItem`, `QuoteItem`, `TopicItem` | one `<li>` each | The one copy of item markup, shared by AnalysisView and Compare table cells. Speaker `unknown` displays as **"Unattributed"** (same word as the server renderer). Quotes use `<q>`; topic titles use `<strong>`; every time goes through `<Timestamp>` |

### Route-local components (not exported; reuse by moving them, not copying)

| Component | File | Notes |
|---|---|---|
| `Shell` | `routes/Shell.tsx` | `<header><nav aria-label="Main">` + `<main><Outlet/></main>` + `ScrollRestoration` |
| `Section` | `AnalysisView.tsx` **and** `Compare.tsx` | Two copies: `<section aria-labelledby><h2 id>`. AnalysisView derives the id from the title; Compare uses `useId()` |
| `NotFound` / `VideoNotFound` | `NotFound.tsx`, `VideoDetail.tsx`, `Compare.tsx`, `Transcript.tsx` | Four variants (§10) |
| `SearchForm`, `ResultItem`, `TimestampLink` | `Search.tsx` | `TimestampLink` is a `<Link aria-label="Open at M:SS"><time>`, the link form of a timestamp for pages with no player (#129 will take it over) |
| `Picker`, `Notices`, `SideBySide`, `Aligned`, `Details` | `Compare.tsx` | Two-column comparison tables from 640 px up; below it (`NARROW_LAYOUT_QUERY`, #466) the same regions hold stacked blocks: `Aligned` and `Details` one `<li class="compare__card">` per row (heading line, then `Stack`, a `<dl>` of A over B, each `<dt>` the table's header text), `SideBySide` the `Stack` alone. `Picker`, `Notices` and the one-run fallback do not change. The seek buttons keep their 44 px hit area |
| `Filters`, `JobsList`, `JobItem` | `Ops.tsx` | Filter selects; the jobs region. `JobsList` holds per-job state (confirmations, expanded error, request in flight) and picks the layout; `JobItem` is a `<tr>` (1152 px and up) or an `<li>` card (below), with the inline retry / cancel confirmations and the error disclosure in the same place in both (#462) |
| `Library`, `SortButton`, `ChannelCell`, `StatusBadge`, `TranscriptCell` | `Library.tsx` | The videos region: the table from 640 px up (`NARROW_LAYOUT_QUERY`), below it one `<li class="library__card">` per video and a "Sort" group of the same four `SortButton`s the table headers hold (`SortHeader` is `<th aria-sort>` around one). Selection and the delete confirmation live in `Library`, above the switch (#466) |
| `CatalogCard`, `CatalogCards` | `components/CatalogCard.tsx` | One catalog or playlist row as `<li class="catalog__card catalog-row--*">` (select box in a 44 x 44 px label, title link, then a `<dl>`) and the labelled region around the `<ul>`; used by `ChannelCatalog.tsx` (`CatalogRows`) and `ImportPlaylist.tsx` (`EntryRows`) below 640 px (`NARROW_LAYOUT_QUERY`, #466). The expanded descriptions and the selection live above the switch |
| `DepthList` | `Ops.tsx` | The queue-depth region: a table from 640 px up (`NARROW_LAYOUT_QUERY`), one `<li>` card per kind below it (kind as heading, a `<dl>` with every state, `dead` last), reusing the `.ops__job` / `.ops__facts` rules; the Ops jobs list keeps its own 1152 px switch (#466) |
| `ChannelsList`, `ChannelRow`, `ChannelCard` | `Ops.tsx` | The "Channels needing attention table" region: a table from 640 px up (`NARROW_LAYOUT_QUERY`), one `<li class="ops__job ops__attention">` per channel below it (title or channel ID as heading, a `<dl>` Conditions, Detected, Guidance when there is a feed gap), sharing the cell content (`ChannelConditions`, `ChannelDetected`, `ChannelGuidance`) with the table row (#466) |
| `DeletedList`, `DeletedItem` | `RecentlyDeleted.tsx` | The deleted-videos region. `DeletedList` holds per-row state (confirming, done, conflict, busy, error) and picks the layout with `NARROW_LAYOUT_QUERY`; `DeletedItem` is a `<tr>` (640 px and up) or an `<li>` card (below), the restore confirmation in the same place in both (#466) |
| `JobProgress` | `components/JobProgress.tsx` | Ops "Progress" column and the video page (#245). Transcribe jobs only: running shows `NN%`, a native `<progress>`, "Elapsed …" and "about N min left" (plus "(rough)" when the estimate rests on the default RTF); pending shows "estimated about N min"; every other kind and state renders nothing. If `updated_at` is 90 s old or more while running, the ETA is replaced by `<strong role="status">no update for N min</strong>` (bold text: no warning colour exists until #124) |
| `Segments` | `Transcript.tsx` | Numbered `<ol start>` of segments with pagination |

### Native elements, and how they are used

| Element | Convention |
|---|---|
| `<button>` | Always an explicit `type`: `"button"` everywhere except the search form's `type="submit"`. **No variants** (primary, secondary, danger, icon) exist. Disabled state is the native `disabled` attribute only |
| `<Link>` (react-router) | Every in-app navigation |
| `<a>` | Only for URLs the router must not own: external YouTube links and `/api/...`. External and printable links use `target="_blank" rel="noopener noreferrer"`. The shell's "API health" link opens in the same tab |
| `<input>` | `type="date"` (Library From/To) and `type="search"` (Search). No text-input styling or placeholders: every input has a visible `<label>` |
| `<select>` | Library status, Ops filters, Compare pickers. "Any" is the empty-value first option. Compare disables (does not hide) the run already picked on the other side |
| `<table>` | Every column header is `<th scope="col">`, and row headers are `<th scope="row">` (Ops job id, depth kind, Compare field and time window) |
| `<ol>` / `<ul>` | `<ol>` where order matters (topics, search results, transcript segments with `start`); `<ul>` otherwise |
| `<time>` | Every timestamp and date-time, with a machine `dateTime` where one is available |
| `<mark>` | Matched search terms, in excerpts and (#455) in the channel name of the result's meta line, and (#468) in the channel's `@handle`, shown after the name only when the handle is why the video matched. Browser default yellow highlight |
| `<q>`, `<strong>`, `<small>`, `<code>`, `<pre>` | Quotes; topic titles and the active channel name; Ops hints and "finished"/"created"; the unknown path on the 404 page; the expanded traceback |

**What does not exist:** modals or dialogs, cards, badges or pills, chips,
icons (no icon set, no SVG, no emoji), spinners or skeletons, toasts,
tooltips, tabs, accordions (beyond one `aria-expanded` toggle), thumbnails or
any `<img>` other than the own-origin channel logo of the Channels page (#447, 7.15),
and an app footer.

---

## 7. Patterns

### 7.1 Page structure and headings

- Every route renders inside `Shell`'s `<main>`. One `<h1>` per page: the view
  name ("Library", "Search", "Ops") or the video title.
- Major blocks are `<section aria-labelledby={h2 id}>` with an `<h2>`. Search
  result titles are `<h3>`.
- Video pages (VideoDetail, Compare) use `<article>`; the others use `<section>`.
- `document.title` is set per page: the video title, `{title} – Transcript`,
  `Compare: {title}`, `Page not found`, `Video not found`. Library, Search and
  Ops leave it as `ytdigest`.

### 7.2 Navigation

- Main nav: Library, Search, Channels (#447), Add channel, Ops, Recently deleted (#236), then "API health" (a plain `<a>` to
  `/api/healthz`), separated by spaces. Each is a `NavLink` with `end` and `viewTransition`, so
  on `/channels/add` only "Add channel" is current and on `/channels` only "Channels" is
  (`aria-current="page"`).
- Video detail links row: "Open on YouTube · Transcript · Compare analyses ·
  Printable version". Each one after the first appears only when it applies:
  a transcript exists; 2 or more analyses exist; an analysis exists.
- Sub-pages link back with text links: "Back to video" (Transcript), "Video
  details" (Compare), "Back to Library" (404 pages).
- "Search this channel" entry points (#478): plain links built by `searchChannelHref(ids)`
  (`/search?channel=A[&channel=B]`, no `q`) in the Library's "Active filters" group, on each
  Channels row and in the catalog header line. Real `<a>`, no request until a query is
  submitted; "Search these channels" in the Library group when several are ticked.

### 7.3 URL is the state

Library (#452): `channel` and `status` are repeated keys (`?channel=A&channel=B&status=done`); an invalid, duplicate or over-cap value drops the whole key. The Filter disclosure (7.8 pattern) opens an inline panel of checkboxes; a change rebuilds the list at once. A header press sorts by that column alone (primary key: flips direction, keeps other keys); headers show a plain arrow. The bulk-delete selection (7.12) is still dropped on any such change.

Search (#467): `q`, `page` and a repeated `channel` (`?q=x&channel=A&channel=B&page=2`), parsed with the Library's channel rules (an invalid, duplicate or over-cap value drops the whole `channel` key with `replace`). Any change to `q` or `channel` resets to page 1; submitting a new query keeps the channels, and an empty box with channels leaves `?channel=...` only. A submit that changes the URL (including the first one from the idle page) lands on the `Results` heading at the top of the viewport (#477); an unchanged query does nothing. The `Channels` picker (#479, 7.4) writes this same `channel` key: a tick or untick pushes `searchHref(q, 1, next)` (page 1, `q` kept; with no `q` just `?channel=`), so the checkboxes always show the URL and nothing is kept locally.

Channels page (#448): `q`, `followed` (`yes`/`no`), `sort` (`title`, `added`, `videos`, `decoded`) and `order` (`asc`/`desc`), each at most once, applied in the browser to the loaded list. A bad or repeated value, a blank or over-long `q`, or an `order` without `sort` drops that key (`replace`); defaults are omitted. Typing in the search box replaces the history entry; the selects push one entry per change.

Filters, page numbers, the search query and the Compare selection live **only**
in the URL search params. Invalid params are dropped with
`setParams(…, { replace: true })`, and the render ignores them, so nothing
invalid is ever requested. Changing any filter resets to page 1. TanStack
Query owns server state; there is no global client-state store.

### 7.4 Forms

- Labels: either the `<label>` wraps the control (Library), or
  `<label htmlFor={useId()}>` (Search, Ops, Compare). Never placeholder-only.
- **Filters apply on change, with no submit button**: the `<form>` has
  `onSubmit={e => e.preventDefault()}` (Library, Ops). Search is the one form
  that submits.
- Validation errors (Search): the input gets `aria-invalid` and
  `aria-describedby` pointing at a `<p role="alert">` below the form, e.g.
  "Search terms are limited to 200 characters". Library's reversed date range
  shows `<p role="alert">'From' is after 'To'</p>` and disables paging.
- "Clear all filters" / "Reset filters" appear only when a filter is active.
  The active channel filter is a `role="group" aria-label="Active filters"`
  with the channel name in `<strong>` and a "Clear" button.
- Search (#467) uses the same "Active filters" group for its channel filter: one chip per channel,
  `Channel: <strong>{name}</strong>` and a `Remove channel filter` button (accessible name
  `Remove channel filter: {name}`); removing a chip moves focus to the `Results` heading, or to the
  search box when there is no query.
- Search channel picker (#479): a `Channels` / `Channels (N)` button (`type="button"`, 7.8 disclosure) in
  the search form's `.filters` row beside `Search`, and a sibling panel after the form
  (`<div class="card filter-panel" role="group" aria-label="Search in channels">`) holding the shared
  `ChannelCheckboxes` fieldset and, while any channel is ticked, a `Clear channels` button (focus then
  moves to the `Channels` button). The picker applies on change, like every filter, and the form still
  only submits the query. **A tick keeps focus on the checkbox** (Tab and Space tick the next one) and
  keeps the scroll; only a chip removal and `Search all channels` move focus to `Results` / the search
  box. **The chip row stays visible while the panel is open** (the Library hides its group while open):
  the after-navigation scroll waits on the chips. Two ticks before the URL has rendered both land (the
  newest written value is the base, as on the Channels page). The list is mounted, and `/channels`
  requested, the first time the panel opens (a search with no channel makes no request); an ID the list
  does not know is shown ticked, labelled with the ID; an empty list says `No channels yet`; at the cap
  (100) the unticked boxes are disabled with `At most 100 channels`. A tick does not scroll to the results.
- The Library's "Active filters" group also holds the search link (#478): "Search this channel"
  with one channel ticked, "Search these channels" with several, after "Manage channel". Both
  are `.link-target` (inline-flex, 44 px high).

- **Add several videos (#240).** Under the single add form, a disclosure
  button `Add several videos` (`aria-expanded`, collapsed by default, §7.8)
  reveals a form with a `<textarea>` labelled `YouTube video URLs or IDs, one per
  line` and `Add videos`. Lines are trimmed and empty ones dropped; zero lines
  (`Enter at least one video URL or ID`) and more than 200
  (`At most 200 videos at a time`) are `role="alert"` messages linked by
  `aria-invalid`/`aria-describedby`, with no request. While the request is pending
  the textarea and button are `disabled` and a `role="status"` reads `Adding N
  videos…`. The result is a polite summary (`Queued N · Already added M · Not
  valid K`, non-zero counts only) over a `<ul>` with one `<li>` per submitted line,
  in order: `Queued: {id}` / `Already added: {id}` with an `Open` link,
  `Line N: same video as line M`, `Line N: not a YouTube video URL or ID (first 60
  characters…)`, `{id}: still being deleted, try again in a minute`, `{id}: could
  not be added`. `Retry these` appears while any line failed or is still being
  deleted. On success the textarea keeps only the invalid, failed and cancelling
  lines. Request errors keep the text and show fixed `role="alert"` copy; nothing
  from the response is shown.

### 7.5 Loading, empty and error states

| State | Pattern | Copy examples |
|---|---|---|
| First load | `<p role="status">` text ending in `…` (U+2026) | "Loading…", "Loading video…", "Loading transcript…", "Loading analyses…" |
| Page switch | the previous page stays visible (TanStack `placeholderData`); a "Loading…" line appears; Previous/Next are `disabled` | — |
| Empty | plain `<p>`, distinct wording for "nothing exists" and "nothing matches" | "Nothing has been processed yet" / "No videos match these filters"; "No channels yet" / "No channels match these filters"; "No dead jobs" |
| Empty, filtered by channel (Search, #467) | live region `No matches in {name}` plus a `Search all channels` button that removes the filter; the hint about common words stays | "No matches in Acme Labs" |
| Past the last page | text plus a link back | "No videos on this page" + "Go to the last page"; Search: "Go to page 1" |
| Error | `role="alert"` container with a short message and a **Retry** button | "Could not load videos", "Could not load the transcript" |
| Database down (HTTP 503) | its own message | "The database is unavailable. Try again shortly." |
| 404 | a "not found" page with a link back | "Video not found" + "Back to Library" |
| Route crash | `RouteError`: "Something went wrong" + "Back to Library" | The thrown error is never read or shown |

Rules: raw server error text is never shown to the user (Ops shows
`last_error` because it is a diagnostic screen). No retry is offered for a
4xx (`queryClient.ts` also does not auto-retry a 4xx; other errors retry up to
2 times). Search hides Retry for a 422.

### 7.6 Pagination

- `<nav aria-label="Pagination">` containing "Previous" and "Next" buttons
  (Ops uses "Older" and "Newest" for its cursor).
- Range text in a live region: `51–100 of 234` (en dash, U+2013); Transcript
  uses `Segments 1–100 of 1 234` with spaces as thousands separators
  (`formatCount`) and also shows "Page N of M" between the buttons.
- Buttons are `disabled` at the ends and while the next page loads.
- After a page change, focus moves to the results `<h2 tabIndex={-1}>`
  (Search "Results", Transcript "Segments"). Search follows the #460 rule like the Library:
  Previous and Next keep the scroll reset off and then bring the `Results` heading to the top of
  the viewport (#477); Back and Forward restore the earlier position.

### 7.7 Confirmation of costly actions (Ops retry)

Inline, inside the table row, never a modal: "Retry" becomes a sentence ("Retry
job #12 (transcribe) for {video}? A transcription can take hours of CPU.") with
"Confirm retry" and "Cancel". Focus moves to "Confirm retry" when it opens and
back to "Retry" on Cancel. Both are `disabled` while the request runs. The
outcome is announced in an `aria-live="polite"` span in the row, or in a
section-level live region if the row has disappeared. In the Ops card layout
(below 1152 px, #462, #465) the confirmation sits in the card's Actions item, same texts and focus;
the state is kept above the layout, so crossing 1152 px does not close it.

#### Cancel processing on the video page (#300)

Same pattern, on the video detail page only. `Cancel processing` (shown while
`active_job` is set and has no `cancel_requested_at`) opens an inline sentence:
"Cancel processing of {title}? Nothing is deleted." plus "A running transcription
starts over if it is resumed." for a `transcribe` job, with `Confirm cancel` and
`Keep processing`. Focus moves to `Keep processing`; `Escape` or `Keep processing`
returns it to `Cancel processing`. Errors are fixed `role="alert"` texts. On success
the status line (`tabIndex={-1}`) takes focus: "Cancelling: {stage}…" with the
hint underneath ("Cancel requested, waiting for the worker (up to 5 s). It then stops
its download or model call.", #395; the page polls every 5 s meanwhile), later
"Processing cancelled ({kind})". On the Ops page the `cancelling` badge is followed by
"Cancel requested {time} · waiting for the worker (up to 5 s)". When the server marks
the request overdue (`cancel_overdue`, #411: 30 s by default, decided on the server so
the page never reads the clock), the video page replaces the hint with a `muted`
paragraph, "The worker has not acknowledged the cancel request yet. It may be in a step
it cannot interrupt, or it may have stopped. A job whose worker has stopped is ended
automatically. To check, an operator can open Ops (GET /api/ops/jobs) and read the
worker logs.", and the Ops row note becomes " · not acknowledged by the worker yet;
check the worker logs". Text only: no alert, no modal, no new button, no seconds. The
response
message reads "Cancel requested: the worker is told within about 5 s and the job
stops at its next checkpoint". Deleting a
video that is processing adds "Processing is stopped and any running work is
discarded." to the delete confirmation.

#### Transcribe with Whisper on the video page (#415)

Same pattern. The video page shows `Transcript source: {label}` whenever a transcript
exists; for `youtube_auto` it is followed by `Transcribe with Whisper`, `disabled` while a
job is active. It opens an inline sentence: "Transcribe {title} with Whisper? A
transcription can take hours of CPU. The auto-generated captions are kept." with
`Confirm transcription` and `Cancel`. Focus moves to `Confirm transcription`; `Cancel` or
`Escape` returns it to the button. The confirmation closes when the request settles; an
error shows a fixed `role="alert"` text.

#### Restart a cancelled video (#326)

Same pattern, on the video detail page. `Restart processing` is shown exactly when
`status = 'idle'` and `last_cancelled` is set, next to the "Processing cancelled
({kind})" note. It opens an inline sentence: "Restart processing of {title}? It is
queued again at the front of the queue." plus "A transcription starts over." for a
`transcribe` job, with `Confirm restart` and `Keep cancelled`. Focus moves to
`Confirm restart` (the Ops retry variant); `Keep cancelled` or `Escape` returns it
to `Restart processing`. Both buttons are `disabled` while the request runs. On
success the status line takes focus. When nothing was restarted, the page shows the
fixed `role="alert"` "Nothing to restart: the video changed. Showing its current
state."; any error shows a fixed `role="alert"` text and closes the confirmation.

#### Estimated analysis cost on the video page (#153)

In the block with `Re-analyse` (shown when `video.transcript !== null`), the Section
pattern with the `<h2>` `Estimated analysis cost` (`components/AnalysisEstimate.tsx`
using the exported `Section` of `AnalysisView.tsx`; data from `useAnalysisEstimate`,
key `['video', id, 'analysis-estimate', latest_analysis_at]`, so a finished
re-analysis, which the video poll sees as a new `latest_analysis_at`, asks again). The `Re-analyse` button has
`aria-describedby` pointing at the section body. One `<li>` per model, in API order,
and the state comes typed from the API: the page never computes a price.

| `state` | Copy |
|---|---|
| `estimated` | `{model}: about $0.0227 (estimate, USD)` (`formatCost`, 4 decimals), and a `<small>` hint `Based on the median of the last {samples} recorded analyses`, plus ` · batch pricing` when `batch` is true |
| `unknown` | `{model}: no estimate` and one sentence by `reason`: `No transcript yet` (`no_transcript`), `No recorded costs for this model yet` (`no_cost_samples`), `No price known for this model` (`no_price`) |
| `free` | `{model}: no API cost` |

An estimate is never a bare `$` figure: the words `estimate` and `USD` are on every
`estimated` row. Loading is `<p role="status">Loading cost estimate…</p>`; an error
is a `role="alert"` with the fixed text `Could not load the cost estimate` and a
`Retry` button (none for a 4xx); raw server text is never shown. A failure stays in
its section: the rest of the page, `Re-analyse` included, keeps working. No icon,
colour or tooltip carries meaning.

### 7.8 Disclosure

Ops `last_error`: the first line, cut to 200 characters with `…`, plus a
`<button aria-expanded>` that switches between "Show full error" and "Hide".
The expanded text is a `<pre>` (§3). In an Ops card it is the Last error item, same behaviour.

Panel disclosures (Library `Filter`, Search `Channels`, #479): one `useDisclosure` hook gives the button `aria-expanded`/`aria-controls`, and the panel `id`/`hidden`; a click outside, focus leaving both button and panel, and Escape close it, and Escape returns focus to the button.

### 7.9 Player and seeking

A page that seeks (Compare; the route wraps it in `PlayerProvider`) renders one
`<Player>` near the top, and every time inside it is a `<Timestamp>` button. On
a page without a provider, the same component renders plain `<time>` text.
Search uses `TimestampLink` instead (opens the detail view). The embed host is
`youtube-nocookie.com`, and no YouTube script is loaded (architecture §9.1).

### 7.10 Text conventions

- **Separator:** ` · ` (middle dot, U+00B7, with spaces) between metadata
  items: "Channel · 2026-09-01 · 12:34", "Model: x · Prompt version: y".
- **Ellipsis:** `…` (U+2026), never three dots.
- **Ranges:** en dash `–` (U+2013). **Missing value in a table cell:** em dash `—`.
- **Dates:** always UTC, never the viewer's locale: `YYYY-MM-DD` for publish
  dates, `YYYY-MM-DD HH:MM UTC` (Ops, Compare pickers),
  `YYYY-MM-DD HH:MM:SS UTC` (Compare details). No `Intl`, no relative times.
- **Durations:** `M:SS` / `H:MM:SS` for media times; `1 h 2 min 3 s` for run
  durations; cost `$0.0123` (4 decimals); absent values say "not recorded".
- **Fallbacks:** "Unknown channel", "Date unknown", "Language unknown",
  "Unattributed", the `video_id` when there is no title.
- **Spelling and case:** British ("Analysed", "Analysing"); sentence case for
  headings and buttons ("Clear all filters", "Swap A and B"); short status
  lines have no full stop, sentences do.

### 7.11 Channel catalog (#242)

`/channels/add` (`AddChannel`) is a one-field form like 7.4 with fixed error
text per status; success opens `/channels/:channelId/catalog` (`ChannelCatalog`).
That page discovers the newest 50 uploads on arrival and offers four range
buttons (`aria-pressed`): Show last 50, Show last 200, Show last 500, Show all
(5,000 at most). Rows are `<tr class="catalog-row catalog-row--even|odd">` by the
row's position in the loaded list, so the stripes stay put when the range
changes; `--selected`, `--known` and `--failed` add an edge, never the only cue:

- every new row has a native checkbox (`aria-label="Select {title}"`); a known row
  has the same checkbox disabled and the text "Already known · {status}";
- description and date show "Loading metadata…" until the planner fills them
  (the page polls every 5 s meanwhile), or "Metadata unavailable" and a per-row
  Retry button;
- a description over 240 characters is cut with a "Show more" `aria-expanded`
  button;
- the bulk action follows 7.7: "Process N selected videos" opens an inline
  sentence ("... Processing may use existing subtitles or download audio and
  transcribe when needed.") with Confirm processing and Cancel; afterwards one
  `<li>` per submitted id ("Queued: {id}", "Already known: {id}", "Rejected: {id}
  — not in this channel catalog") and an `aria-live` summary;
- the selection lives in the route; a range change keeps an id only while it is
  still a new row of the loaded range.

The stripes use the existing `--color-bg` and `--color-th-bg` tokens (light theme only, as the rest of the stylesheet is for v1).

Below 640 px (#466 item 5) the rows are cards (`.catalog__card`, in a region "Channel
uploads" with no `tabIndex`): a 44 x 44 px label around the checkbox (same
`aria-label`) and the title link as the heading line, then a `<dl>` Description
(text and Show more, "Metadata unavailable" with Retry, or "Loading metadata…"),
Published and Status. The `catalog-row--*` classes are on the card, so the stripe,
the selected edge and the known and failed edges carry over, and "New · Selected",
"Already known · …" and "Metadata unavailable" still say it in text. The selection
and the expanded descriptions are kept in `ChannelCatalog`, above the layout switch.
From 640 px up the table is unchanged, its wrapper is now a `role="region"` labelled
"Channel uploads" with `tabIndex={0}`, and `.catalog-table` has `min-width: 38rem`
(it was 48rem), so it no longer scrolls at 640 px with ordinary text.

#### Channel section and its two actions (#340)

Above the range buttons, a `<section class="card" aria-labelledby>` with
`<h2>Channel</h2>` reads "{title} {handle} · Following since {YYYY-MM-DD} · {N} videos in
the Library" (UTC; the channel ID when the title is null or empty; the handle (#476) is a muted `<span>` after the title, omitted when `null`, wrapping with `overflow-wrap: anywhere`; "Not followed"
for an unfollowed channel, which also shows "New uploads are not checked. Add the
channel again to follow it from now on." and a link to `/channels/add`). A 404 shows
"Channel not found" + "Back to Library"; 503 and network errors use the 7.5 alert
with Retry.

`Unfollow channel` (followed channels only) and `Delete channel and its videos` each
open an inline sentence (7.7, never a modal), one at a time, with the opener
`disabled` while its confirmation is open:

- unfollow: "Stop following {title}? Its {N} videos stay in the Library. New uploads
  are no longer checked, and an unfinished backfill is cancelled." with `Confirm
  unfollow` and `Keep following`; focus goes to `Keep following`, and Escape or
  `Keep following` returns it to `Unfollow channel`. Success announces "Channel
  unfollowed" (plus " · Backfill cancelled") in the section's polite live line
  (`tabIndex={-1}`, focused), and the section then reads "Not followed";
- delete: "Delete {title} and all {N} of its videos, including videos you added by
  URL? Their transcripts, summaries and stored audio are permanently removed and any
  processing is stopped. Following the channel again will not bring these videos
  back; adding a video by its URL processes it again." (with no videos: "Delete
  {title}? It has no videos in the Library.") with `Confirm delete` and `Cancel`;
  focus goes to `Cancel`. Success opens the Library with the one-shot notice
  "Channel deleted · {N} videos removed" (a 404 counts as deleted: "Channel deleted").

Both buttons are `disabled` while a request runs, and a failure (429, 503, other)
keeps the confirmation open with a `role="alert"` and a fixed text. The Library's
"Active filters" group shows a "Manage channel" link to the channel's page next to
Clear.

The header line (`Channel {id} · Videos from this channel · Search this channel · Add another
channel`, #478) links to `/search?channel={id}`, also for a channel that is not followed, and
not on the "Channel not found" page. "Videos from this channel" and "Search this channel" are
`.link-target` (44 px high).

### 7.15 Channels page (#447)

`/channels` (and `/channels/`) lists every channel in the library, followed or not:
`<h1>Channels</h1>` with a primary "Add channel" link (`/channels/add`) beside it, then
`<ul aria-label="Channels">` with one `<li class="card channel-row">` per channel, from
`useChannels` (first page, nothing paginated; "Showing N of T channels" appears only when
`total` exceeds the items received). Followed channels come first, then the unfollowed,
each group in the API's order (title, no title last) by default. Above the list a
`<form class="card filters">` (shown only once channels were loaded) holds `Search channels`
(`type="search"`, 100 characters; it matches the title, the channel ID and the handle, case-insensitively, with or without a leading `@`), `Show` (All channels, Following, Not followed), `Sort by`
(Followed first, Title, Date added, Videos in the Library, Decoded) and `Order` (only with an
explicit sort; picking a key sets its default direction), plus "Clear all filters" while `q` or
`followed` is set. The state lives in the URL (7.3) and works on the loaded channels, so no
request is made. Any explicit sort is one flat list. While a filter is set a
`role="status"` line reads `{X} of {Y} channels match`; with none passing, "No channels match
these filters" and a "Clear all filters" button replace the list ("No channels yet" stays for
an empty library). Changing a control closes an open confirmation.
Loading is `<p role="status">Loading channels…</p>`; a failure is the 7.5 alert with fixed
text ("The database is unavailable. Try again shortly." for 503, "Could not load the
channels." otherwise) and Retry, except for a 4xx. No channels: "No channels yet" and the
Add channel link, no list.

A row, logo on the left, text and actions to its right (the actions wrap under the text at
narrow widths):

- **Logo**: `<img src="/api/channels/{id}/logo" alt="" width="48" height="48" loading="lazy">`
  when `has_logo`; when it is false, or the image fails to load, an empty `aria-hidden`
  placeholder of the same size (surface fill, border; no icon, emoji or initial);
- the title in `<strong>`, the display name (#449): the custom name, else the YouTube title, else the
  channel ID; and a text `.badge`:
  "Following" or "Not followed" (told by the text and the left border, never colour alone);
- when the channel has a handle (#476), a muted line directly under the title and badge with the
  handle text alone (`@veritasium`, as stored, no `Handle:` label); nothing when it is `null`. Plain
  text, not a link, and it wraps (`overflow-wrap: anywhere`) so a 61-character handle never widens
  the card; it stays visible in edit-name mode;
- a muted line `Added {YYYY-MM-DD} · {N} video(s) in the Library · decoded {N}` (UTC; "Date
  unknown" when it does not parse; counts through `formatCount`) and a second one
  `{N} on YouTube, checked {YYYY-MM-DD}` or "not checked yet";
- when the row has a custom name and a YouTube title, a muted line `YouTube title: {title}` (hidden
  otherwise);
- actions, each with the title in its accessible name: an "Open" link to the catalog
  (`aria-label="Open {title}"`), "Unfollow {title}" for a followed channel or "Follow {title}"
  for an unfollowed one, and "Delete {title}"; all at least 44x44 px. A "Search this channel" link
  (`aria-label="Search this channel: {title}"`, #478) follows "Open", to `/search?channel={id}`; it is
  shown for followed and unfollowed rows and in edit-name or confirmation mode (it mutates nothing).

Edit name (#449, migration `0028`). Each row has an "Edit name" button
(`aria-label="Edit name of {title}"`, text label). It replaces the `<strong>` and badge with an inline form
(never a modal): `<input type="text">` labelled "Channel name" (visible `<label>`), pre-filled with the
custom name (empty when none), `placeholder` the YouTube title (the channel ID when none), `maxLength` 100,
`autocomplete="off"`, then "Save" (primary) and "Cancel"; the actions wrap under the input at 320 px. Focus
goes to the input. Only one row is in edit mode: opening another drops the first draft. Save (or Enter) sends
one `PATCH` with the trimmed text, `null` when it is empty; an unchanged value closes with no request. Escape
or Cancel closes with no request and returns focus to that row's "Edit name". While the request runs the
input and both buttons are `disabled`. Success closes the form and the polite status line takes focus:
`Renamed to {name}`, or after a reset `Name reset to {YouTube title}` (`Name reset` without one); the row may
move, because the list order follows the display name. Failure keeps the form and the draft with a fixed
`role="alert"`: `The name is invalid.` (422), `This channel no longer exists.` (404), `The database is
unavailable. Try again shortly.` (503), else `Could not save the name.`. A row with a custom name also shows
a "Reset name" button (`aria-label="Reset name of {title}"`) that sends `null` with no confirmation, like Follow.

Unfollow and Delete open the catalog page's inline confirmation (7.7, 7.11, never a modal),
with the same sentences, produced by one shared module (`lib/channelConfirm.ts`) used by
both pages; focus goes to the safe button, Escape or the safe button closes it and returns
focus to the row's opener, and only one confirmation is open on the page at a time. While a
request runs the confirmation and the row's buttons are `disabled`, a second click sends
nothing, and a failure keeps the confirmation open with a fixed `role="alert"`. The page's
polite status line (`aria-live`, `tabIndex={-1}`) takes focus after a success, because the
row the focus was on has moved: "Channel unfollowed" (plus " · Backfill cancelled"),
"Channel deleted · N videos removed" (the page does not navigate, unlike the catalog page), or
"Following {title} from now on". Follow sends `POST /channels` with the channel ID, with no
confirmation (cheap and reversible); the button reads "Following…" and is `disabled` while it
runs, and a failure shows the registration error text in the row.

### 7.12 Library bulk delete (#234)

The Library table has a first column `<th scope="col">Select</th>` with a native
checkbox per row (`aria-label="Select {title}"`, the video ID without a title).
Above the table, a `role="group" aria-label="Selection"` holds "Select all on
this page", "Clear selection", "Delete N selected videos" and a
`aria-live="polite"` line ("No videos selected" / "N selected"). The selection
is route-local, never in the URL, and is dropped on any page, filter or sort
change, so only videos on screen can be deleted. Processing rows are
selectable (a delete stops their job, #303).

The action follows 7.7 with the safer focus of the detail-page delete: an
inline sentence ("Delete N videos? Their transcripts, summaries and stored audio
will be permanently removed. RSS and channel backfill will not bring them back;
adding a video by its URL processes it again.", plus "Processing of K of them is
stopped." when any is processing) with "Confirm delete" and "Cancel". Focus moves
to Cancel when it opens; Escape or Cancel closes it and returns focus to the
delete button. Every control and checkbox is `disabled` while the request runs.
On success the same live line, now focused (`tabIndex={-1}`), reads "Deleted N
videos" (plus " · M were already deleted"). Errors keep the confirmation open
with a `role="alert"` and fixed text per status (422, 429, 503, other); the API
is all-or-nothing, so nothing is shown as deleted after an error.

Below 640 px (#466 item 4) the list is cards (`.library__card`): a 44 x 44 px label
around the checkbox (same `aria-label`) and the title link as the heading line, then a
`<dl>` Channel (the filter button, or the plain name), Published, Status (the badge) and
Transcript (link or "Not yet"). The sort buttons of the table headers move to a
`role="group" aria-label="Sort"` above the cards with the same text, rank marks and
`aria-label`s; `aria-sort` stays on the table's `<th>`. The selection, the group above
and an open confirmation do not depend on the layout, so crossing 640 px keeps them.
The table's Status column wraps between words and its cell padding is 0.375rem
horizontally, so the table fits 640 px (200% zoom on 1280 px) without scrolling.

### 7.13 Playlist import (#343)

`/playlists/import` (`ImportPlaylist`, linked from the Library as `Import a
playlist` under the add-video forms) follows the catalog's selection pattern
(7.11) for a public playlist. A one-field form (7.4) `YouTube playlist URL` +
`Show videos` sends one `POST /playlists/resolve`; the trimmed URL is kept in the
`url` search param (7.3, an empty or over-long one is dropped), so a reload shows
the same listing. While it runs a `role="status"` reads `Loading playlist… This
can take up to a minute.`; a failure keeps the input and shows a fixed
`role="alert"` per status (422, 404, 503, 502, 429, network). The listing shows
the title (`Untitled playlist`), `{n} videos` or `Showing the first 200 of {total}
videos`, and a table (`Select`, `Title`, `Status`) on the catalog row classes:
new entries have a checkbox (`aria-label="Select {title}"`, the video ID without a
title); known ones have it disabled and `Already known · {status}`; a tombstone
reads `Already known · Deleted` plus `Deleted · restore it from Recently deleted`
and has no link. An empty playlist reads `This playlist has no videos`. Below 640 px
(#466 item 5) the entries are the catalog's cards, a `<dl>` with Status only, in a region
"Playlist videos"; the table's wrapper is a labelled, focusable `role="region"` too.

The `Selection` group (`Select all new`, `Clear selection`, `Add N selected
videos`, polite `N selected`) is the catalog's; loading another playlist clears
it. The action follows 7.7: `Add N videos from this playlist? They are queued with
new uploads and processed in order; this can take a while.` with `Confirm` and
`Cancel`, focus on `Confirm`, back on the action after `Cancel`, Escape or the
answer. Confirm sends one `POST /videos/batch` (the Library's hook, #240) with the
selected IDs in playlist order and disables the whole group while it runs. The
results are #240's: a polite summary and one `<li>` per ID (`Queued`, `Already
added`, `still being deleted`, `could not be added`) with `Retry these`; the
playlist is then re-read so submitted rows read `Already known · Queued`. A
double-submit guard latches after a success and is released by an error or by a
change of the selection. `web/src/lib/selection.ts` holds the toggle shared with
the catalog and `lib/batchSubmit.ts` the summary shared with #240.

### 7.14 Recently deleted (#236)

`/deleted` (`RecentlyDeleted`, nav item after Ops) lists the deletion tombstones
(`GET /deleted-videos`, #239), newest first, under an intro line: `Deleted videos
are gone for good. Restoring one adds it again and processes it from the start;
its earlier summaries are not recovered.` The table has `Title` (title, else the
video ID, plus `Open on YouTube` only for a valid ID), `Channel` (title, else
ID, else `Unknown channel`), `Deleted` (`YYYY-MM-DD HH:MM UTC` in `<time
dateTime>`) and `Action`. Loading, empty (`No deleted videos`), error and
pagination (50 per page, page in the URL) are 7.5 and 7.6; the page size is a
prop so tests use 2.

Below 640 px (#466) the table is a list of cards (`.deleted__card`, sharing its
rules with `.ops__job` by selector) in the same `role="region"`
`aria-label="Deleted videos"`, without `tabIndex` (nothing scrolls): the title with its
`Open on YouTube` link is the heading line, then a `<dl>` with `Channel`, `Deleted` and `Action`
(the `Restore` button, or the result text and `Open video`, or the busy text; the
`aria-live="polite"` wrapper moves with it). The confirmation opens inside the card. What the
owner has open (`confirming`, `done`, `conflict`, busy, error) lives in `DeletedList`, above
the switch, so crossing 640 px keeps an open confirmation with focus in it. From 640 px up (and
without `matchMedia`) the table is as described above.

`Restore` (`aria-label="Restore {title}"`) follows 7.7: `Restore {title}? It is
processed again from the start, which can take a while.` with `Confirm restore`
and `Cancel`; focus goes to `Confirm restore` and returns to `Restore` on Cancel
or Escape. Confirm sends one `POST /videos` with `{url: <video_id>}` through
`useSubmitVideo`, which also invalidates `deleted-videos`. On success the row
reads `Restored: processing again` + `Open video`, and a section-level polite
line (`Restored {title}: processing again`, `tabIndex={-1}`) takes focus because
the row leaves on refetch. A row with `restorable: false`, or one whose `POST`
returned 409 (the list is refetched), shows `Still stopping its processing. Try
again in a minute.` and no button. 422, 429, 503 and network failures keep the
confirmation open with a `role="alert"` and fixed text.

---

## 8. Accessibility patterns in use

| Pattern | Where |
|---|---|
| Landmarks: `header`, `nav aria-label="Main"`, `main`, `nav aria-label="Pagination"`, `form role="search"` | Shell, list views, Search |
| `section aria-labelledby` → `h2` | AnalysisView, Compare, Ops |
| `role="status"` / `aria-live="polite"` for loading text, result counts and retry outcomes | all views |
| `role="alert"` for errors and validation | all views (exceptions in §10) |
| `aria-invalid` + `aria-describedby` on an invalid input | Search |
| `aria-expanded` on a disclosure button | Ops |
| `aria-label` naming icon-less controls that show only a time: "Seek to 1:02", "Open at 1:02" (visible text is part of the name) | Timestamp, Search |
| `aria-label` that starts with the visible text: a result's channel link `{name}, search only in this channel`; the chip button `Remove channel filter: {name}` (#467) | Search |
| `th scope="col"` / `scope="row"` on every table | Library, Compare, Ops |
| Programmatic focus: results heading after paging; confirm button in and out | Search, Transcript, Ops |
| Native `disabled` rather than `aria-disabled` | all buttons |
| Descriptive iframe `title` | Player |
| `<html lang="en">` | `index.html` |
| Nothing relies on colour; status, matches and errors are all text | everywhere (trivially, since there is no colour) |

Contrast, focus indicators and target sizes are the browser defaults today, so
the bar for styled views is the one the styling issues set (from #120's acceptance criteria): body and status text 4.5:1 (WCAG AA),
meaningful borders and fills 3:1, visible focus at 3:1, touch targets at least
44×44px, no horizontal page scroll at 360px wide or at 200% zoom on 1280px,
any animation stopped under `prefers-reduced-motion: reduce`, and no state
told apart by colour alone. Light + dark (§11).

---

## 9. Hard constraints for whoever styles the app

- **CSP** (`ops/nginx.conf`, architecture §11.3): `default-src 'self'`,
  `style-src 'self' 'unsafe-inline'`, `img-src 'self' https://i.ytimg.com data:`,
  `frame-src https://www.youtube-nocookie.com`. So: no Google Fonts or other
  font or CSS CDN (fonts fall under `default-src 'self'` and must be
  self-hosted and bundled); images only from our origin, YouTube thumbnails or
  `data:` URIs; inline `style` attributes are fine.
- **Channel logo** (#447): the only `<img>` the app has. Its URL is
  `/api/channels/{id}/logo`, same origin, so `img-src 'self'` already covers it and the
  CSP is unchanged; it is built only from an ID that passed `parseChannelId`, and nothing
  is requested from Google or any other origin.
- **Thumbnails**, if a view wants them: built only from a `video_id` matching
  `^[A-Za-z0-9_-]{11}$`, as `https://i.ytimg.com/vi/<id>/mqdefault.jpg`, with
  `alt=""`, `loading="lazy"` and a fixed size (detail in #120).
- **No new npm dependency without asking** (AGENTS.md -> Rules).
- **Tests stay green unchanged:** styling must not edit or remove a test
  assertion (#120). Tests are role- and text-based, so keep accessible names
  and copy stable.
- **React Compiler is on:** do not hand-memoise with `useMemo`/`useCallback`.
  `Compare.source.test.ts` enforces this for the Compare files; the rule applies
  everywhere.

---

## 10. Known gaps and inconsistencies in the current code

Not design decisions, just drift to fix or settle when styling lands:

- **No current-page indicator** in the main nav (`Link`, not `NavLink`; no
  `aria-current`). There is no skip-to-content link.
- **Error markup varies.** Library and Transcript use
  `<div role="alert"><p/><button>Retry</button></div>`. Ops puts the button
  inside `<p role="alert">`. Compare's alert `<p>` leaves the button outside
  it. VideoDetail's load error is an `<h1>` + `<p>` + button with **no**
  `role="alert"`.
- **Loading markup varies.** Ops ("Loading queue depth…", "Loading jobs…") and
  Search ("Searching…") are plain `<p>`, not `role="status"` (Search's live
  region carries the result text instead).
- **Four not-found variants.** `NotFound.tsx`, VideoDetail and Compare say
  "Back to Library" and set `document.title`. Transcript's `VideoNotFound`
  links "Library" and sets no title.
- **Duplicates:** the `Section` component (§6) and the speaker-roster list
  (AnalysisView and Compare) each exist twice.
- **Pagination text differs:** only Transcript shows "Page N of M".
- **Code style:** `routes/Transcript.tsx` uses double quotes and semicolons;
  every other file uses single quotes and no semicolons. There is no
  formatter config to enforce either.
- **Leftovers:** `src/App.tsx` (an `<h1>ytdigest</h1>`) is used only by its
  own test. architecture.md §9 names `ClaimList.tsx`, but the file is
  `components/ClaimItem.tsx`.
- **Wide tables** have a narrow layout (#466): below 640 px Recently deleted, the Ops queue depth, Ops channels needing
  attention, Compare, the Library, the channel catalog and the playlist import are cards or stacked blocks; from 640 px up
  they are tables, whose region scrolls sideways only when a row is wider than it (see Responsive for the measured
  limits). Ops jobs has its own switch (#462, #465): below 1152 px it
  renders no table but a `role="region"` `aria-label="Jobs list"` holding a `<ul>` of `<li>` cards (no
  `tabIndex`, since it does not scroll). A card starts with the video link and `Job #id`, then a
  `<dl>` whose `<dt>` are the old column headers, in this order: State, Actions, Kind, Progress,
  Attempts, Error class, Time, Last error. Progress, Actions and Last error are omitted when empty
  (no placeholder dash); the `<dd>` contents are the cell contents. The CSS is `ops__cards`
  (list reset), `ops__job` (card padding and divider), `ops__job-head` (title line, 44 px link),
  `ops__facts` / `ops__fact` (label over value, `<dt>` in `--color-muted`), and `.ops__job .btn`,
  `.ops__confirm`, `pre` rules that repeat the table's nowrap buttons and wrapping confirmation.
  From 1152 px up the table is used. It has no min-width and no sideways scroll of its own to
  rely on: Actions stays fully inside the region, at least 16 px from its right edge, with no
  scrolling, at 1152 px and wider, with a font up to about 20% wider than the default (e2e checks
  DejaVu Sans plus 0.06em letter-spacing); beyond that, only a still-wider font pushes Actions out,
  and it is then reachable by scrolling the region. Last error, the last column, is the flexible one: it adds no intrinsic width
  (`contain: inline-size`), keeps a 4.5rem floor, and its collapsed text is clipped to four lines
  (Show full error opens all of it). If the other columns ever outgrow the region, only Last
  error, right of Actions, goes past the edge and scrolls. The other columns are only as wide as
  their longest unbreakable word: no word, number, date or error class in Kind to Time breaks
  inside itself (only spaces wrap); the State badge stays on one line and its note is capped at
  7rem; Video is clamped to three lines (the full title is its `title`); Progress is 5rem
  wide; the error class is a size down; Actions stacks its buttons and confirmations in a column
  of at most 12rem. Ops jobs columns, in order: Job, Video,
  Kind, State, Progress, Attempts, Error class, Time, Actions, Last error
  (Actions before the long error text, #461).
- **Buttons in table cells:** a button whose label is a short verb (Retry,
  Cancel processing, Restore) does not wrap: `white-space: nowrap` with
  `overflow-wrap: normal`, so the cell widens instead (Library, Recently
  deleted and Ops jobs tables). "Show full error" is prose-length and may
  wrap between words, never inside one.

---

## 11. Design tokens: Hybrid direction (#124)

Owner decision: **Option C — Hybrid**, a modern, balanced direction.

### Colour tokens

| Use | Value | Notes |
|---|---|---|
| Text (primary) | `#1f2937` | 14.7:1 on white |
| Text (secondary/muted) | `#6b7280` | 4.8:1 on white |
| Background (main) | `#ffffff` | |
| Background (surface, cards) | `#f9fafb` | Soft lift from main |
| Border | `#e5e7eb` | Divides regions and table cells (decorative, exempt from 1.4.11) |
| Control border | `#6b7280` | `.input`/`.btn` outline; 4.8:1 on bg and card (`#ffffff`), 4.6:1 on surface (`#f9fafb`) |
| Link | `#7c3aed` | Purple, 5.7:1 on white |
| Link (visited) | `#a855f7` | Lighter purple, 4.0:1 on white (below AA for body text; visited state only) |
| Link (hover/focus) | `#6d28d9` | Darker purple |
| Focus ring | `#7c3aed` | 3px solid, 2px offset (5.7:1 on white) |
| Success | `#10b981` | Green, 2.5:1 on white: border/fill only, never text |
| Warning | `#f59e0b` | Amber, 2.2:1 on white: border/fill only, never text |
| Danger | `#ef4444` | Red, 3.8:1 on white: border/fill only, never text |
| Highlight | `#fef3c7` | Yellow, a background fill under dark text |

### Typography

| Element | Font | Size | Weight | Line-height |
|---|---|---|---|---|
| `body` | system-ui, sans-serif | 16px | 400 | 1.5 |
| `h1` | system-ui, sans-serif | 1.875rem (30px) | 600 | 1.2 |
| `h2` | system-ui, sans-serif | 1.5rem (24px) | 600 | 1.3 |
| `h3` | system-ui, sans-serif | 1.25rem (20px) | 600 | 1.4 |
| `label` | system-ui, sans-serif | 14px | 500 | 1.4 |
| `small`, `.muted` | system-ui, sans-serif | 14px | 400 | 1.4 |
| code, pre | monospace | 14px | 400 | 1.5 |

### Spacing scale

All values in rem (16px base).

| Name | Value | Uses |
|---|---|---|
| xs | 0.25rem | Gaps in tight layouts |
| sm | 0.5rem | Input padding, close items |
| md | 1rem | Standard padding, gaps |
| lg | 1.5rem | Section spacing, major gaps |
| xl | 2rem | Page-level breaks |
| 2xl | 3rem | Full-page breaks |

Applied: body padding `1rem`; section margin `1.5rem 0 0.5rem`; input padding `0.5rem 0.75rem`; card padding `1rem`; list item margin `0.5rem 0`.

### Layout

- **Max width:** `72rem` (1152px) on every page, one value (`--content-width`) shared by the nav, `<main>` and `.page`, so no page is narrower than another
- **Content padding:** `1rem` on sides; `1.5rem` vertical between sections
- **Card styling:** white background, `1rem` padding, `6px` border-radius, `0 2px 8px rgba(0,0,0,0.08)` shadow
- **Table styling:** `th` background `#f3f4f6`, `border-bottom 2px solid #e5e7eb`; `td` padding `0.75rem`, `border-bottom 1px solid #e5e7eb`
- **Form inputs:** `1rem` width, `0.5rem 0.75rem` padding, `1px solid` control-border (`--color-control-border`), `4px` border-radius, focus ring on focus

### App shell

`Shell.tsx` uses `.shell-header`, `.shell-nav`, `.shell-nav__link` (active state
via react-router `NavLink`, class `active` plus `aria-current="page"`) and
`.shell-main` (max width `--content-width`, centred). Only existing tokens are
used; no new token was added.

### Dark mode (#211)

The SPA is light + dark. Light values live once on bare `:root`; the dark
blocks only redefine tokens (`color-scheme: dark` included), so no component
rule hard-codes a colour.

Behaviour:

- **Default from the OS.** With no stored choice, `@media (prefers-color-scheme: dark)`
  applies `:root:not([data-theme="light"])`. Light remains the default when the
  OS has no dark preference.
- **Toggle.** An icon-only button in the shell header (a moon in light mode, a
  sun in dark mode: the theme it switches to) whose `aria-label` and `title` are
  "Switch to dark theme" / "Switch to light theme", so its name reflects the
  state, sets `data-theme` on `<html>`
  to `light` or `dark`. `:root[data-theme="dark"]` and the `:not([data-theme="light"])`
  guard make the explicit choice win both ways (OS light + dark chosen, OS dark
  + light chosen). `color-scheme` follows, so native controls, scrollbars and
  date pickers match.
- **Persistence, no flash.** The choice is kept in `localStorage` under `theme`
  (reads/writes are try/catch guarded). `public/theme-init.js` is a classic
  script in `<head>` that sets `data-theme` before first paint. It is a file,
  not an inline script, because the production CSP is `script-src 'self'`.
  `src/theme.ts` (`useTheme`) owns the toggle state and follows live OS changes
  while no choice is stored.
- **Motion.** Only route changes animate (#163): an opted-in navigation gets the UA
  root cross-fade via the View Transitions API, disabled by its own
  `::view-transition-*` reduced-motion rule. A `prefers-reduced-motion: reduce` rule
  disables transitions and animations in case one is added.

Dark token table (contrast on `#111827` bg unless noted; text on tints measured
with primary text):

| Use | Light | Dark | Notes (dark) |
|---|---|---|---|
| Text | `#1f2937` | `#f3f4f6` | 16.1:1 on bg, 13.3:1 on surface |
| Muted | `#6b7280` | `#9ca3af` | 7.0:1 on bg, 5.8:1 on surface |
| Background | `#ffffff` | `#111827` | |
| Surface | `#f9fafb` | `#1f2937` | |
| Border | `#e5e7eb` | `#4b5563` | 2.3:1 on bg, divider only (decorative; never used for control outlines) |
| Control border | `#6b7280` | `#7c8596` | `.input`/`.btn` outline, WCAG 1.4.11 (3:1). Dark: 4.8:1 on bg `#111827`, 3.95:1 on surface/card `#1f2937` (worst case). Light: 4.8:1 / 4.6:1 (see above). Distinct from Border so dividers stay light |
| Link | `#7c3aed` | `#a78bfa` | 6.5:1 on bg, 5.4:1 on surface |
| Link (visited) | `#a855f7` | `#c4b5fd` | 9.6:1 |
| Link (hover/focus) | `#6d28d9` | `#ddd6fe` | 12.8:1 |
| Focus ring | `#7c3aed` | `#a78bfa` | 3px solid, 6.5:1 on bg |
| Success | `#10b981` | `#34d399` | 9.2:1, border only |
| Warning | `#f59e0b` | `#fbbf24` | 10.6:1, border only |
| Danger | `#ef4444` | `#f87171` | 6.4:1, border only |
| Highlight | `#fef3c7` | `#713f12` | 7.9:1 with text |
| Success tint | `#ecfdf5` | `#0f2e26` | text 13.3:1 |
| Warning tint | `#fffbeb` | `#33270a` | text 13.3:1 |
| Danger tint | `#fef2f2` | `#3a1517` | text 14.7:1 |
| Table header | `#f3f4f6` | `#273449` | text 11.4:1 |
| Card | `#ffffff` | `#1f2937` | new token; the shadow is invisible on dark, so the card lifts via surface |
| Hover fill | `#f9fafb` | `#374151` | new token; button hover |
| Text on link fill | `#ffffff` | `#111827` | new token; primary button text, 6.5:1 on the dark link |

Status badges and alerts keep the left border as the non-colour cue. The
printable page (`services/api/render.py`) keeps its own light print styles.

### CSS approach

**Global stylesheet** (`web/index.css`). Rules:

1. Base styles on `body`, headings, links
2. Component classes for `.card`, `.btn`, `.input`, `.badge`, `.alert`
3. Layout helpers: `.page`, `.row`, `.filters`, `.field`, `.table-scroll`, `.pagination` (no `.mt-*` style utilities exist)
4. **No CSS-in-JS, no Tailwind, no new dependency** (unless owner approves)
5. Keep semantic HTML intact; styling must not replace role, aria-* or label conventions

### Button variants

- **Primary:** purple background (`#7c3aed`), white text, `0.5rem 1rem` padding, `4px` radius, hover darker
- **Secondary:** white background, `#1f2937` text, `1px solid` control-border (`--color-control-border`), `4px` radius, hover `#f9fafb`
- **Disabled:** `opacity: 0.5`, `cursor: not-allowed` (native `disabled` attribute)
- **No icon buttons:** every button has visible text

### Badge & label treatment

Coloured text on the tints fails WCAG AA (amber on its tint is about 2:1, green about 2.4:1), so badges keep the primary text colour and carry status in a 4px left border:
- Success: `#10b981` left border on `#ecfdf5` background
- Warning: `#f59e0b` left border on `#fffbeb` background
- Danger: `#ef4444` left border on `#fef2f2` background
- Default: `#6b7280` left border on `#f9fafb`
- All: `4px` border-radius, `0.25rem 0.5rem` padding, font-size `14px`

### Responsive behavior

- **Tables on mobile:** stack columns vertically on narrow screens (every table below 640 px, Ops jobs below 1152 px, a JavaScript query, see Responsive); from there up the table scrolls horizontally inside its labelled region with `overflow-x: auto` only when it must
- **Player on Transcript:** full-width at top, `16:9` aspect ratio (inline style already set)
- **No horizontal scroll** at 360px or at 200% zoom on 1280px

### Focus and touch targets

- **Focus ring:** `3px solid #7c3aed`, `2px` offset
- **Touch targets:** minimum `44×44px` for all interactive elements (buttons, links, inputs)
- **Visible focus:** maintained at all zoom levels

### Fonts

System stack only (no new dependency):
```
font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
```

This is cross-platform, built-in, and complies with CSP (`default-src 'self'`).

---
