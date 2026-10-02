import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve, sep } from "node:path";

// Under jsdom import.meta.url is not a file URL, so the tree is located from
// the working directory Vitest runs in (frontend/), and checked.
export const FRONTEND_DIR = resolve(process.cwd());
export const SRC_DIR = join(FRONTEND_DIR, "src");
if (!existsSync(join(SRC_DIR, "api", "http.ts"))) {
  throw new Error(`Run the tests from frontend/: ${SRC_DIR} is not the dashboard source tree.`);
}

export interface SourceFile {
  /** Path relative to src/, with forward slashes. */
  path: string;
  absolute: string;
  text: string;
}

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

export function isTestFile(path: string): boolean {
  return path.startsWith("test/") || path.startsWith("__tests__/") || /\.test\.tsx?$/.test(path);
}

export function readSourceFiles({ includeTests }: { includeTests: boolean }): SourceFile[] {
  return walk(SRC_DIR)
    .filter((file) => /\.(ts|tsx)$/.test(file))
    .map((absolute) => ({
      absolute,
      path: relative(SRC_DIR, absolute).split(sep).join("/"),
      text: readFileSync(absolute, "utf8"),
    }))
    .filter((file) => includeTests || !isTestFile(file.path));
}
