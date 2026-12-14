import { useSyncExternalStore } from "react";

function mediaList(query: string): MediaQueryList | null {
  return typeof window !== "undefined" &&
    typeof window.matchMedia === "function"
    ? window.matchMedia(query)
    : null;
}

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
