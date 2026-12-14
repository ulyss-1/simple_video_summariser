// List pages keep their state in the URL, and every URL change would otherwise
// make Shell's ScrollRestoration jump to the top of the page (#460).
//
// A control that only changes how the current list is shown (sort, filter,
// clear, select, search box) passes KEEP_SCROLL: the window scroll position
// stays. Paging passes it too and then calls showListTop, so the reader lands
// at the top of the list rather than at the page top (the list starts below the
// forms) or at the bottom where the Next button was. Back and Forward still
// restore the earlier entry's position: they are not navigations with options.
export const KEEP_SCROLL = { preventScrollReset: true } as const

/** Brings the top of a list into view. jsdom has no scrollIntoView. */
export function showListTop(el: Element | null | undefined): void {
  if (el !== null && el !== undefined && typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ block: 'start' })
  }
}
