/**
 * Default data source of the /university/* explorer.
 *
 * "api":     the real backend: the imported university SQLite registry (/api/v2/university-registry/*) and the
 *            SocietyTwin placement engine (/api/v2/placement/runs) with the synthetic applicants each run generates.
 * "fixture": the deterministic synthetic registry, cohort and illustrative browser allocation, kept for demos and
 *            tests. Chosen explicitly (top bar or `?source=fixture`) and always labelled as fixture data.
 *
 * This is a source constant rather than an environment variable on purpose: the workbench keeps environment values out
 * of the client bundle (next.config.ts, scripts/check_bundle.sh).
 */
export type UniversitySourceMode = "fixture" | "api";

export const UNIVERSITY_DATA_SOURCE: UniversitySourceMode = "api";
