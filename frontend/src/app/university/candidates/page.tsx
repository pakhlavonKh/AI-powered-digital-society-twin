"use client";

import Link from "next/link";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading, UnavailableState } from "@/components/States";
import { CandidateExplorer } from "@/components/university/CandidateExplorer";
import { FixtureNotice, SnapshotGate } from "@/components/university/Gate";
import { candidateStateFromParams, candidateStateToParams, type CandidateUrlState } from "@/lib/university/candidates";
import { uniHref, useRuns, useUniversitySource } from "@/lib/university/context";
import type { RegistrySnapshot } from "@/lib/university/types";
import { useUrlParams } from "@/lib/university/urlState";
import { useApi } from "@/lib/useApi";

/**
 * URL: `run` (absent = first run, `none` = no run), `cohort` (used only without a run), `candidate` (detail),
 * plus the filter parameters in candidateStateToParams.
 */
function Explorer({ snapshot }: { snapshot: RegistrySnapshot }) {
  const { params, update: replace } = useUrlParams();
  const source = useUniversitySource();
  const runs = useRuns();
  const cohorts = useApi(`uni:${source.id}:cohorts`, (signal) => source.listCohorts(signal));
  if (runs.error) return <ErrorState error={runs.error} onRetry={runs.reload} what="simulation runs" />;
  if (cohorts.error) return <ErrorState error={cohorts.error} onRetry={cohorts.reload} what="cohorts" />;
  if (!runs.data || !cohorts.data) return <Loading what="cohorts and runs" />;
  if (source.origin === "api" && runs.data.length === 0) {
    return (
      <UnavailableState title="No synthetic candidates yet.">
        Each placement run generates its own synthetic applicant cohort. Run a scenario in{" "}
        <Link href={uniHref("/university/scenarios", params.get("snapshot"))}>Scenario Setup</Link> to create one.
      </UnavailableState>
    );
  }

  const runParam = params.get("run");
  const runId = runParam === "none" ? null : runParam ?? runs.data[0]?.run_id ?? null;
  const run = runs.data.find((r) => r.run_id === runId);
  const cohortId = run?.cohort_id ?? params.get("cohort") ?? cohorts.data[0]?.cohort_id ?? "";
  return (
    <CandidateExplorer snapshot={snapshot} cohorts={cohorts.data} runs={runs.data} cohortId={cohortId} runId={run ? run.run_id : null}
      state={candidateStateFromParams(params)} selected={params.get("candidate")}
      onChange={(s: CandidateUrlState) => replace((p) => { const n = candidateStateToParams(s, p); for (const k of [...p.keys()]) p.delete(k); n.forEach((v, k) => p.append(k, v)); })}
      onRun={(id) => replace((p) => { p.set("run", id ?? "none"); p.delete("page"); if (!id) p.set("cohort", cohortId); else p.delete("cohort"); })}
      onCohort={(id) => replace((p) => { p.set("cohort", id); p.set("run", "none"); p.delete("page"); p.delete("candidate"); })}
      onSelect={(id) => replace((p) => { if (id) p.set("candidate", id); else p.delete("candidate"); })} />
  );
}

export default function CandidatesPage() {
  return (
    <>
      <PageHeader title="Candidates">
        Explore synthetic candidate profiles, scores, preferences, eligibility and placement outcomes. These are fictional applicants generated for the
        placement simulation, not real student records; their scores are synthetic, not official YKS results, and outcomes come from the selected run.
      </PageHeader>
      <FixtureNotice kind="candidates" />
      <SnapshotGate>{(snapshot) => <Explorer snapshot={snapshot} />}</SnapshotGate>
    </>
  );
}
