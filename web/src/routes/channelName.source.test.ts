import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// #449: `title` / `channel_title` carry the display name, so a page shows a channel's name
// by reading them. `youtube_title` is only for the Channels page's edit control (the
// placeholder and the "YouTube title" line), the hooks that validate the shape, the hook
// that reads the rename answer, and the generated API types.

const SRC = fileURLToPath(new URL("..", import.meta.url));

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name)
      ? [path]
      : [];
  });
}

describe("youtube_title", () => {
  it("appears only where the Channels page edit control and the shape checks need it", () => {
    const users = sources(SRC)
      .filter((path) => readFileSync(path, "utf8").includes("youtube_title"))
      .map((path) => relative(SRC, path).replaceAll("\\", "/"))
      .sort();

    expect(users).toEqual([
      "api/schema.d.ts",
      "hooks/useChannels.ts",
      "hooks/useRenameChannel.ts",
      "routes/Channels.tsx",
    ]);
  });
});
