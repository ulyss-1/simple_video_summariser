// @vitest-environment jsdom
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useMediaQuery } from "./useMediaQuery";

function Probe({ fallback }: { fallback: boolean }) {
  return (
    <p>{useMediaQuery("(min-width: 640px)", fallback) ? "wide" : "narrow"}</p>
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
    expect(matchMedia).toHaveBeenCalledWith("(min-width: 640px)");
    mq.matches = true;
    act(() => listeners.forEach((l) => l()));
    expect(screen.getByText("wide")).toBeTruthy();
    unmount();
    expect(listeners.size).toBe(0);
  });
});
