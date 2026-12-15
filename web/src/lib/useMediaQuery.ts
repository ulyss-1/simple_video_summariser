import { useSyncExternalStore } from "react";

function mediaList(query: string): MediaQueryList | null {
  return typeof window !== "undefined" &&
    typeof window.matchMedia === "function"
    ? window.matchMedia(query)
    : null;
}

/**
 * Tables are tables from this width up and stacked cards below (#466; the Ops
 * jobs list has its own, wider switch, WIDE_QUERY in lib/ops.ts, #465). The
 * only place the 640 px literal is written: a CSS width media query is not
 * used (design-system.md, "Responsive"); a source-scan test pins this.
 */
export const NARROW_LAYOUT_QUERY = "(min-width: 640px)";

/**
 * Whether a CSS media query matches now, and again after it changes (#462).
 * Without `window.matchMedia` (jsdom, an old engine) it returns `fallback`.
 */
export function useMediaQuery(query: string, fallback: boolean): boolean {
  return useSyncExternalStore(
    (notify) => {
      const mq = mediaList(query);
      mq?.addEventListener("change", notify);
      return () => mq?.removeEventListener("change", notify);
    },
    () => mediaList(query)?.matches ?? fallback,
    () => fallback,
  );
}
