import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LibraryState } from "../lib/library";
import { LibraryFilters } from "./LibraryFilters";

const ids = ["a", "b", "c"].map((c) => "UC" + c.repeat(22));

afterEach(cleanup);

function channelsFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            items: ids.map((channel_id, i) => ({
              channel_id,
              title: `Chan ${i}`,
              youtube_title: `Chan ${i}`,
              custom_title: null,
              video_count: 1,
              active: true,
              added_at: "2026-09-01T00:00:00Z",
              decoded_count: 0,
              has_logo: false,
              youtube_video_count: null,
              youtube_checked_at: null,
              handle: null,
            })),
            total: 3,
            offset: 0,
            limit: 200,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      ),
    ),
  );
}

const state = (channels: string[]): LibraryState => ({
  channels,
  from: null,
  to: null,
  statuses: [],
  sorts: [{ sort: "published", order: "desc" }],
  page: 1,
});

describe("LibraryFilters search link (#478)", () => {
  function mountWith(channels: string[]) {
    channelsFetch();
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <MemoryRouter>
          <LibraryFilters
            state={state(channels)}
            seenTitles={new Map()}
            onChange={() => {}}
            onClearAll={() => {}}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it("is absent with no channel ticked", () => {
    mountWith([]);
    expect(screen.queryByRole("link", { name: /^Search th/ })).toBeNull();
  });

  it("says this channel for one, with its href", () => {
    mountWith([ids[0] as string]);
    expect(
      screen
        .getByRole("link", { name: "Search this channel" })
        .getAttribute("href"),
    ).toBe(`/search?channel=${ids[0]}`);
  });

  it("says these channels for several, carrying every ID in order, and has no Manage channel", () => {
    mountWith([ids[1] as string, ids[0] as string]);
    expect(
      screen
        .getByRole("link", { name: "Search these channels" })
        .getAttribute("href"),
    ).toBe(`/search?channel=${ids[1]}&channel=${ids[0]}`);
    expect(screen.queryByRole("link", { name: "Manage channel" })).toBeNull();
  });

  it("is absent while the filter panel is open, like the group", () => {
    mountWith([ids[0] as string]);
    fireEvent.click(screen.getByRole("button", { name: "Filter (1)" }));
    expect(screen.queryByRole("link", { name: "Search this channel" })).toBeNull();
  });
});

describe("LibraryFilters channel cap", () => {
  it("disables unticked channels and says so at the injected cap, while ticked ones stay operable", async () => {
    channelsFetch();
    const onChange = vi.fn();
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <MemoryRouter>
          <LibraryFilters
            state={state([ids[0] as string, ids[1] as string])}
            seenTitles={new Map()}
            onChange={onChange}
            onClearAll={() => {}}
            maxChannels={2}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Filter (2)" }));
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: "Chan 2" })).toBeTruthy(),
    );
    expect(
      (screen.getByRole("checkbox", { name: "Chan 2" }) as HTMLInputElement)
        .disabled,
    ).toBe(true);
    expect(
      (screen.getByRole("checkbox", { name: "Chan 0" }) as HTMLInputElement)
        .disabled,
    ).toBe(false);
    expect(screen.getByText("At most 2 channels")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Chan 0" }));
    expect(onChange).toHaveBeenCalledWith({ channels: [ids[1]] });
  });
});
