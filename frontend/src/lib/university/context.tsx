"use client";

import { useSearchParams } from "next/navigation";
import { createContext, useContext, useSyncExternalStore, type ReactNode } from "react";
import { useApi } from "../useApi";
import { createApiSource } from "./apiSource";
import { UNIVERSITY_DATA_SOURCE, type UniversitySourceMode } from "./config";
import { createFixtureSource } from "./fixtureSource";
import { createLocalPreviewSource, localPreviewRequested } from "./localPreviewSource";
import type { UniversityDataSource } from "./source";

const sources = new Map<UniversitySourceMode, UniversityDataSource>();

/** One source per mode, created once per browser session. */
export function getUniversitySource(mode: UniversitySourceMode): UniversityDataSource {
  if (!sources.has(mode)) sources.set(mode, mode === "api" ? createApiSource() : createFixtureSource());
  return sources.get(mode)!;
}

/** The configured default source (the registry API). */
export function getDefaultUniversitySource(): UniversityDataSource {
  return getUniversitySource(UNIVERSITY_DATA_SOURCE);
}

// ---------------------------------------------------------------- source choice (URL `?source=`, remembered for the tab)

const STORE_KEY = "societytwin.university.source";
const listeners = new Set<() => void>();

function isMode(v: string | null | undefined): v is UniversitySourceMode {
  return v === "api" || v === "fixture";
}

function storedMode(): UniversitySourceMode | null {
  try {
    const v = typeof window !== "undefined" ? window.sessionStorage.getItem(STORE_KEY) : null;
    return isMode(v) ? v : null;
  } catch {
    return null;
  }
}

/** Remember the explorer's data source for this browser tab, so links without `?source=` keep it. */
export function rememberSourceMode(mode: UniversitySourceMode): void {
  try {
    if (storedMode() === mode) return;
    window.sessionStorage.setItem(STORE_KEY, mode);
  } catch { /* storage blocked: the URL parameter still works */ }
  listeners.forEach((l) => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

/**
 * The explorer's data source mode: `?source=api|fixture` when given, else the mode remembered for this tab, else the
 * configured default. The server render always uses the default; the remembered mode applies after hydration.
 */
export function useSourceMode(): UniversitySourceMode {
  const params = useSearchParams();
  const stored = useSyncExternalStore(subscribe, storedMode, () => null);
  const requested = params.get("source");
  if (isMode(requested)) return requested;
  return stored ?? UNIVERSITY_DATA_SOURCE;
}

const SourceContext = createContext<UniversityDataSource | null>(null);

/** Optional: inject a different source (tests). Without it the chosen source is used. */
export function UniversitySourceProvider({ source, children }: { source: UniversityDataSource; children: ReactNode }) {
  return <SourceContext.Provider value={source}>{children}</SourceContext.Provider>;
}

const localSources = new Map<string, UniversityDataSource>();

/**
 * The injected source, else the opt-in local preview (`?source=local-preview`, development builds only), else the
 * chosen mode's source (registry API by default; the synthetic fixture on request). Logos resolve from each record's
 * official_university_code whichever source supplies it.
 */
export function useUniversitySource(): UniversityDataSource {
  const injected = useContext(SourceContext);
  const params = useSearchParams();
  const mode = useSourceMode();
  if (injected) return injected;
  if (localPreviewRequested(params)) {
    const scope = params.get("scope") === "logos" ? "logos" : "all";
    if (!localSources.has(scope)) localSources.set(scope, createLocalPreviewSource(scope));
    return localSources.get(scope)!;
  }
  return getUniversitySource(mode);
}

export function useUniversityCapabilities() {
  const source = useUniversitySource();
  return useApi(`uni:${source.id}:caps`, (signal) => source.capabilities(signal));
}

/**
 * The registry snapshot in use: `?snapshot=` when given, otherwise the newest snapshot. A requested snapshot that does
 * not exist is reported as missing; nothing else is substituted.
 */
export function useSelectedSnapshot() {
  const source = useUniversitySource();
  const params = useSearchParams();
  const requested = params.get("snapshot");
  const list = useApi(`uni:${source.id}:snapshots`, (signal) => source.listSnapshots(signal));
  const snapshots = list.data ?? [];
  const byId = requested ? snapshots.find((s) => s.snapshot_id === requested) ?? null : null;
  const fallback = !requested ? [...snapshots].sort((a, b) => (a.imported_at < b.imported_at ? 1 : -1))[0] ?? null : null;
  const snapshot = requested ? byId : fallback;
  return {
    snapshot, snapshotId: snapshot?.snapshot_id ?? null, snapshots, requested,
    missingId: requested && list.data && !byId ? requested : null,
    loading: list.loading, error: list.error, reload: list.reload,
  };
}

export function useCatalogue(snapshotId: string | null) {
  const source = useUniversitySource();
  return useApi(snapshotId ? `uni:${source.id}:catalogue:${snapshotId}` : null, (signal) => source.getCatalogue(snapshotId!, signal));
}

export function useRuns(nonce = 0) {
  const source = useUniversitySource();
  return useApi(`uni:${source.id}:runs:${nonce}`, (signal) => source.listRuns(signal));
}

export function useRun(runId: string | null) {
  const source = useUniversitySource();
  return useApi(runId ? `uni:${source.id}:run:${runId}` : null, (signal) => source.getRun(runId!, signal));
}

/** Same-origin link within the dashboard that keeps an explicitly chosen snapshot. */
export function uniHref(path: string, snapshot: string | null, extra?: Record<string, string | null | undefined>): string {
  const [base, query = ""] = path.split("?");
  const params = new URLSearchParams(query);
  if (snapshot) params.set("snapshot", snapshot);
  for (const [k, v] of Object.entries(extra ?? {})) {
    if (v === undefined || v === null || v === "") params.delete(k);
    else params.set(k, v);
  }
  const s = params.toString();
  return s ? `${base}?${s}` : base;
}
