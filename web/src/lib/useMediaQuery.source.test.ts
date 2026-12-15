import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { NARROW_LAYOUT_QUERY } from "./useMediaQuery";

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory()
      ? sources(`${dir}/${e.name}`)
      : /\.(ts|tsx|css)$/.test(e.name)
        ? [`${dir}/${e.name}`]
        : [],
  );
}

describe("the narrow-layout breakpoint (#466)", () => {
  it("is 640 px", () => {
    // Built from parts so this file is not itself a second place the literal is written.
    expect(NARROW_LAYOUT_QUERY).toBe(["(min-width:", "640px)"].join(" "));
  });

  it("is written in exactly one source file, lib/useMediaQuery.ts", () => {
    const root = fileURLToPath(new URL("..", import.meta.url));
    const hits = sources(root).filter((f) =>
      /["'`]\(min-width:\s*640px\)["'`]/.test(readFileSync(f, "utf8")),
    );
    expect(hits.map((f) => f.slice(root.length).replace(/^\//, ""))).toEqual([
      "lib/useMediaQuery.ts",
    ]);
  });
});
