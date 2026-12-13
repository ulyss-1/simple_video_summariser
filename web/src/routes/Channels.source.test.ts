import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const FILES = [
  "Channels.tsx",
  "../components/ChannelFilters.tsx",
  "../components/ChannelLogo.tsx",
  "../hooks/useChannels.ts",
  "../hooks/useRegisterChannel.ts",
  "../hooks/useUnfollowChannel.ts",
  "../hooks/useDeleteChannel.ts",
  "../lib/channels.ts",
  "../lib/channelConfirm.ts",
];

const read = (file: string) =>
  readFileSync(new URL(file, import.meta.url), "utf8");

describe("channels page source", () => {
  it.each(FILES)("%s never injects HTML", (file) => {
    expect(read(file)).not.toMatch(
      /dangerouslySetInnerHTML|innerHTML|insertAdjacentHTML/,
    );
  });

  it.each(FILES)(
    "%s does not hand-memoise (the React Compiler does)",
    (file) => {
      expect(read(file)).not.toMatch(/useMemo|useCallback/);
    },
  );

  it.each(FILES)(
    "%s builds API calls through the typed client, never a literal fetch",
    (file) => {
      expect(read(file)).not.toMatch(/\bfetch\(/);
    },
  );

  it("builds the logo URL only from a validated channel ID and never names another origin", () => {
    const src = read("../components/ChannelLogo.tsx");
    expect(src).toContain("parseChannelId");
    expect(src).not.toMatch(/https?:\/\//);
  });

  it("both pages take their confirmation sentences from the shared module", () => {
    const catalog = read("ChannelCatalog.tsx");
    expect(catalog).toContain("unfollowConfirmText");
    expect(catalog).not.toContain("Stop following");
    expect(read("Channels.tsx")).toContain("unfollowConfirmText");
  });
});
