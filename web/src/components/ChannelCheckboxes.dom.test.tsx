import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChannelCheckboxes } from "./ChannelCheckboxes";

const ids = ["a", "b", "c"].map((c) => "UC" + c.repeat(22));
const UNKNOWN = "UC" + "z".repeat(22);

afterEach(cleanup);

function item(channel_id: string, title: string | null) {
  return {
    channel_id,
    title,
    youtube_title: title,
    custom_title: null,
    video_count: 1,
    active: true,
    added_at: "2026-09-01T00:00:00Z",
    decoded_count: 0,
    has_logo: false,
    handle: null,
    youtube_video_count: null,
    youtube_checked_at: null,
  };
}

function stubChannels(reply: () => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(reply));
}

const ok = (items: ReturnType<typeof item>[]) => () =>
  Promise.resolve(
    new Response(
      JSON.stringify({ items, total: items.length, offset: 0, limit: 200 }),
      { status: 200, headers: { "content-type": "application/json" } },
    ),
  );

function show(props: Partial<Parameters<typeof ChannelCheckboxes>[0]> = {}) {
  const onToggle = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <ChannelCheckboxes selected={[]} onToggle={onToggle} {...props} />
    </QueryClientProvider>,
  );
  return onToggle;
}

const box = (name: string) =>
  screen.getByRole("checkbox", { name }) as HTMLInputElement;

describe("ChannelCheckboxes", () => {
  it("says Loading channels… while the list loads", () => {
    stubChannels(() => new Promise(() => {}));
    show();
    expect(screen.getByRole("status").textContent).toBe("Loading channels…");
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("shows a fixed alert, not the server's text, when the list fails", async () => {
    stubChannels(() =>
      Promise.resolve(
        new Response(JSON.stringify({ detail: "secret" }), { status: 500 }),
      ),
    );
    show();
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        "Could not load channels",
      ),
    );
  });

  it("lists one box per channel by display name and reports the ID toggled", async () => {
    stubChannels(ok(ids.map((id, i) => item(id, `Chan ${i}`))));
    const onToggle = show({ selected: [ids[0] as string] });
    await waitFor(() => expect(box("Chan 1")).toBeTruthy());
    expect(box("Chan 0").checked).toBe(true);
    expect(box("Chan 1").checked).toBe(false);
    fireEvent.click(box("Chan 1"));
    expect(onToggle).toHaveBeenCalledWith(ids[1]);
  });

  it("shows an ID the list does not know first, ticked and labelled with the ID", async () => {
    stubChannels(ok([item(ids[0] as string, "Chan 0")]));
    show({ selected: [UNKNOWN] });
    await waitFor(() => expect(box(UNKNOWN)).toBeTruthy());
    expect(box(UNKNOWN).checked).toBe(true);
    const labels = screen
      .getAllByRole("checkbox")
      .map((c) => c.closest("label")?.textContent);
    expect(labels).toEqual([UNKNOWN, "Chan 0"]);
  });

  it("uses a title seen elsewhere for an unlisted ID", async () => {
    stubChannels(ok([]));
    show({ selected: [UNKNOWN], seenTitles: new Map([[UNKNOWN, "Seen"]]) });
    await waitFor(() => expect(box("Seen")).toBeTruthy());
  });

  it("does not show an unlisted ID while the list is loading", () => {
    stubChannels(() => new Promise(() => {}));
    show({ selected: [UNKNOWN] });
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("disables unticked boxes and says so at the injected cap", async () => {
    stubChannels(ok(ids.map((id, i) => item(id, `Chan ${i}`))));
    show({ selected: [ids[0] as string, ids[1] as string], maxChannels: 2 });
    await waitFor(() => expect(box("Chan 2")).toBeTruthy());
    expect(box("Chan 2").disabled).toBe(true);
    expect(box("Chan 0").disabled).toBe(false);
    expect(screen.getByText("At most 2 channels")).toBeTruthy();
  });

  it("shows the empty text only when one is given", async () => {
    stubChannels(ok([]));
    show({ emptyText: "No channels yet" });
    await waitFor(() =>
      expect(screen.getByText("No channels yet")).toBeTruthy(),
    );
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("shows nothing for an empty list when no empty text is given", async () => {
    stubChannels(ok([]));
    show();
    await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
    expect(screen.queryByText("No channels yet")).toBeNull();
  });
});
