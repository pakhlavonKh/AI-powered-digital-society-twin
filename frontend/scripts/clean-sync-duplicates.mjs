#!/usr/bin/env node
// Remove file-sync conflict copies from Next's generated build folder (.next/ only).
//
// Folder-sync services (iCloud Drive "Documents", Dropbox, OneDrive) keep copies such as "routes.d 2.ts" or "app 3" when
// Next rewrites generated files while a sync is in progress. Next's tsconfig includes .next/types/**/*.ts, so a stale
// "routes.d 2.ts" redeclares PageProps/LayoutProps and breaks `tsc`; stale manifests can also confuse `next start`.
//
// Only entries inside .next/ are considered, and only when they are named "<name> <n><ext>" AND the original
// "<name><ext>" exists next to them. Source files are never touched. `--check` lists without deleting (exit 1 if any).
import { existsSync, readdirSync, rmSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const dirArg = process.argv.indexOf("--dir");
const root = dirArg > 0 ? resolve(process.argv[dirArg + 1]) : resolve(dirname(fileURLToPath(import.meta.url)), "..", ".next");
const check = process.argv.includes("--check");
const COPY = /^(.+?) (\d+)((?:\.[A-Za-z0-9_-]+)*)$/;

function scan(dir, found) {
  let entries;
  try {
    entries = readdirSync(dir);
  } catch {
    return found;
  }
  for (const name of entries) {
    const full = join(dir, name);
    const m = COPY.exec(name);
    if (m && existsSync(join(dir, `${m[1]}${m[3]}`))) {
      found.push(full);
      continue; // a duplicate directory is removed as a whole; do not descend into it
    }
    if (statSync(full, { throwIfNoEntry: false })?.isDirectory()) scan(full, found);
  }
  return found;
}

if (!existsSync(root)) process.exit(0);
const found = scan(root, []);
for (const p of found) {
  if (check) console.log(`sync duplicate: ${relative(process.cwd(), p)}`);
  else rmSync(p, { recursive: true, force: true });
}
if (found.length) console.log(`${check ? "Found" : "Removed"} ${found.length} sync-conflict duplicate(s) in .next/`);
process.exit(check && found.length ? 1 : 0);
