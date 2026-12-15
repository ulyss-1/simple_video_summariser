// @vitest-environment jsdom
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NARROW_LAYOUT_QUERY, useMediaQuery } from "./useMediaQuery";

function Probe({ fallback }: { fallback: boolean }) {
  return (
    <p>{useMediaQuery(NARROW_LAYOUT_QUERY, fallback) ? "wide" : "narrow"}</p>
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("useMediaQuery", () => {
  it("returns the fallback without matchMedia", () => {
    render(<Probe fallback />);
    expect(screen.getByText("wide")).toBeTruthy();
  });

  it("follows the query and its change event, and unsubscribes on unmount", () => {
    const listeners = new Set<() => void>();
    const mq = {
      matches: false,
      addEventListener: (_: string, l: () => void) => listeners.add(l),
      removeEventListener: (_: string, l: () => void) => listeners.delete(l),
    };
    const matchMedia = vi.fn(() => mq);
    vi.stubGlobal("matchMedia", matchMedia);
    const { unmount } = render(<Probe fallback />);
    expect(screen.getByText("narrow")).toBeTruthy();
    expect(matchMedia).toHaveBeenCalledWith(NARROW_LAYOUT_QUERY);
    mq.matches = true;
    act(() => listeners.forEach((l) => l()));
    expect(screen.getByText("wide")).toBeTruthy();
    unmount();
    expect(listeners.size).toBe(0);
  });
});
