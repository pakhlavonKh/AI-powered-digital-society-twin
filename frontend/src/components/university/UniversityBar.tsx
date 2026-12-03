"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect } from "react";
import type { UniversitySourceMode } from "@/lib/university/config";
import { rememberSourceMode, useSelectedSnapshot, useSourceMode, useUniversityCapabilities } from "@/lib/university/context";
import { snapshotLabel } from "@/lib/university/labels";
import { Badge } from "../StatusBadge";
import { SourceBadge } from "./common";

/** Top bar for /university/* explorer pages: shows active snapshot, fixture vs API provenance, and link to /university studio. */
export function UniversityBar() {
  const { snapshot, snapshots, missingId, loading, error } = useSelectedSnapshot();
  const caps = useUniversityCapabilities();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const mode = useSourceMode();
  const requestedMode = params.get("source");
  // A `?source=` link sets the mode for this tab, so later links without it keep the same data.
  useEffect(() => { if (requestedMode === "api" || requestedMode === "fixture") rememberSourceMode(requestedMode); }, [requestedMode]);
  const switchSource = (next: UniversitySourceMode) => {
    rememberSourceMode(next);
    const q = new URLSearchParams(params.toString());
    q.set("source", next);
    for (const k of ["snapshot", "program", "page", "candidate", "run", "cohort", "a", "b"]) q.delete(k);
    router.replace(`${pathname}?${q.toString()}`);
  };
  const select = (id: string) => {
    const next = new URLSearchParams(params.toString());
    next.set("snapshot", id);
    for (const k of ["program", "page", "candidate", "run", "a", "b"]) next.delete(k);
    router.replace(`${pathname}?${next.toString()}`);
  };
  const exec = caps.data?.execution;
  return (
    <div className="topbar" role="region" aria-label="University data source">
      <div className="topbar-caption">TÜRKİYE <span>/</span> UNIVERSITY SIMULATION</div>
      <div className="build-field">
        <label htmlFor="snapshot-select">Registry snapshot</label>
        <select id="snapshot-select" value={snapshot?.snapshot_id ?? missingId ?? ""} onChange={(e) => select(e.target.value)} disabled={loading || snapshots.length === 0}
          title={snapshot ? snapshot.snapshot_id : undefined}>
          {missingId ? <option value={missingId}>{missingId} (not found)</option> : null}
          {snapshots.length === 0 ? <option value="">{loading ? "Loading snapshots…" : "No snapshot available"}</option> : null}
          {snapshots.map((s) => <option key={s.snapshot_id} value={s.snapshot_id} title={s.snapshot_id}>{snapshotLabel(s)}</option>)}
        </select>
      </div>
      {caps.data?.origin !== "local_preview" ? (
        <div className="build-field">
          <label htmlFor="source-select">Data source</label>
          <select id="source-select" value={mode} onChange={(e) => switchSource(e.target.value as UniversitySourceMode)}>
            <option value="api">Registry API (official data, synthetic applicants)</option>
            <option value="fixture">Synthetic fixture (demo)</option>
          </select>
        </div>
      ) : null}
      <div className="row small" aria-live="polite">
        {caps.data ? <SourceBadge origin={caps.data.origin} /> : null}
        {exec ? (
          exec.mode === "fixture_preview" ? <Badge tone="fake" glyph="◇" title={exec.detail}>Execution: fixture preview only</Badge>
            : exec.mode === "api" ? <Badge tone="good" glyph="✓" title={exec.detail}>Execution: placement API</Badge>
              : <Badge tone="warn" glyph="!" title={exec.detail}>Execution unavailable</Badge>
        ) : null}
        {caps.data?.origin === "local_preview" ? <Badge tone="info" glyph="·" title="Remove ?source=local-preview from the URL to return to the fixtures.">Explorer mode: local preview</Badge> : null}

        <Link className="button small" href="/university">Placement Studio →</Link>
      </div>
      {missingId ? <Badge tone="crit" glyph="!">Snapshot {missingId} does not exist; nothing else was selected</Badge> : null}
      {error ? <Badge tone="crit" glyph="!">Snapshots unavailable: {error.message}</Badge> : null}
    </div>
  );
}
