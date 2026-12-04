"use client";

import { useState } from "react";
import { Notice } from "@/components/Notices";
import { ErrorState, Loading } from "@/components/States";
import { StatTile } from "@/components/StatTile";
import { Badge } from "@/components/StatusBadge";
import {
  v2,
  toApiError,
  type ApiError,
  type LabExperimentResult,
  type LabOverviewResponse,
} from "@/lib/api/v2";
import { fmtInt, fmtPct } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export function MultiModelLabPanel() {
  const overview = useApi("v2:lab:overview", (signal) => v2<LabOverviewResponse>("/lab/overview", { signal }));

  const [scenarioId, setScenarioId] = useState("ankara_transit_fare_hike_20pct");
  const [selectedCohorts, setSelectedCohorts] = useState<string[]>([
    "tr_synthetic_ankara_v1",
    "matraix_reference_v1",
  ]);
  const [selectedAgents, setSelectedAgents] = useState<string[]>(["rule_v1", "logit_v1"]);
  const [sampleSize, setSampleSize] = useState(8);
  const [running, setRunning] = useState(false);
  const [runErr, setRunErr] = useState<ApiError | null>(null);
  const [activeExp, setActiveExp] = useState<LabExperimentResult | null>(null);

  const toggleItem = (list: string[], setList: (next: string[]) => void, id: string) => {
    if (list.includes(id)) {
      if (list.length > 1) setList(list.filter((x) => x !== id));
    } else {
      setList([...list, id]);
    }
  };

  const runPairedExperiment = async () => {
    setRunning(true);
    setRunErr(null);
    try {
      const res = await v2<LabExperimentResult>("/lab/experiments", {
        method: "POST",
        body: {
          scenario_id: scenarioId,
          cohort_ids: selectedCohorts,
          agent_ids: selectedAgents,
          sample_size: sampleSize,
          seed: 42,
          randomized_agent_order: true,
        },
      });
      setActiveExp(res);
      overview.reload();
    } catch (e) {
      setRunErr(toApiError(e));
    } finally {
      setRunning(false);
    }
  };

  const loadStoredExperiment = async (expId: string) => {
    setRunErr(null);
    try {
      const res = await v2<LabExperimentResult>(`/lab/experiments/${encodeURIComponent(expId)}`);
      setActiveExp(res);
    } catch (e) {
      setRunErr(toApiError(e));
    }
  };

  if (overview.error) {
    return <ErrorState error={overview.error} onRetry={overview.reload} what="multi-model lab" />;
  }
  if (!overview.data) {
    return <Loading what="multi-model simulation lab" />;
  }

  const data = overview.data;

  return (
    <div className="stack">
      <Notice tone="warn" title="Research Guardrail: Separated Cohorts & Inter-Model Agreement ≠ Empirical Truth">
        <code>TR_SYNTHETIC</code> and <code>MATRAIX_REFERENCE</code> cohorts are strictly isolated and preserve missing
        covariates without silent imputation. Pairwise engine agreement, JSD, and Cohen&apos;s κ quantify divergence across
        methods — never ground-truth Turkish accuracy.
      </Notice>

      <section className="card stack" aria-labelledby="lab-cohorts-h">
        <h2 id="lab-cohorts-h">Canonical Persona Cohorts &amp; Attribute Coverage</h2>
        <div className="table-wrap">
          <table>
            <caption>
              Available cohorts with source population, license disclosure, and explicit non-imputed attribute coverage.
            </caption>
            <thead>
              <tr>
                <th>Cohort</th>
                <th>Type</th>
                <th className="num">Personas</th>
                <th className="num">Car Cov.</th>
                <th className="num">Income Cov.</th>
                <th className="num">Age Bracket</th>
                <th>Provenance Disclosure</th>
              </tr>
            </thead>
            <tbody>
              {data.cohorts.map((c) => (
                <tr key={c.cohort_id}>
                  <th>
                    <code>{c.cohort_id}</code>
                    <div className="small muted">{c.datasets.join(", ")}</div>
                  </th>
                  <td>
                    <Badge tone={c.cohort_type === "TR_SYNTHETIC" ? "info" : "neutral"}>{c.cohort_type}</Badge>
                  </td>
                  <td className="num">{fmtInt(c.n_personas)}</td>
                  <td className="num">{fmtPct(c.attribute_coverage.car_ownership?.coverage_rate ?? 0, 0)}</td>
                  <td className="num">{fmtPct(c.attribute_coverage.household_income_try?.coverage_rate ?? 0, 0)}</td>
                  <td className="num">{fmtPct(c.attribute_coverage.age_group?.coverage_rate ?? 0, 0)}</td>
                  <td className="small">{c.provenance_disclosure}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card stack" aria-labelledby="lab-agents-h">
        <h2 id="lab-agents-h">Registered Behavioral Agent Adapters</h2>
        <div className="table-wrap">
          <table>
            <caption>Common BehavioralAgent interface across local baselines, GPU QLoRA, and external adapters.</caption>
            <thead>
              <tr>
                <th>Agent ID</th>
                <th>Engine</th>
                <th>Model / Version</th>
                <th>Status</th>
                <th>Probabilities / Abstain</th>
              </tr>
            </thead>
            <tbody>
              {data.agents.map((a) => (
                <tr key={a.agent_id}>
                  <th>
                    <code>{a.agent_id}</code>
                  </th>
                  <td className="small">{a.agent_type}</td>
                  <td className="small">
                    <code>{a.model_name}</code> ({a.model_version})
                  </td>
                  <td>
                    <Badge tone={a.health.available ? "good" : "warn"}>
                      {a.health.available ? "Ready" : "Unavailable"}
                    </Badge>
                  </td>
                  <td className="small">
                    {a.capabilities.supports_probabilities ? "Yes" : "No"} /{" "}
                    {a.capabilities.supports_abstention ? "Explicit ABSTAIN" : "No"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card stack" aria-labelledby="lab-runner-h">
        <h2 id="lab-runner-h">Run Paired Multi-Model Experiment (Type 1 &amp; Type 2)</h2>
        {runErr ? <ErrorState error={runErr} onRetry={runPairedExperiment} what="paired experiment" /> : null}
        <div className="stack">
          <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
            <div className="field" style={{ minWidth: 280 }}>
              <label htmlFor="lab-scenario">Scenario</label>
              <select id="lab-scenario" value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
                {data.scenarios.map((s) => (
                  <option key={s.scenario_id} value={s.scenario_id}>
                    {s.scenario_id} — {s.title}
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ width: 120 }}>
              <label htmlFor="lab-sample">Sample / Cohort</label>
              <input
                id="lab-sample"
                type="number"
                min={2}
                max={32}
                value={sampleSize}
                onChange={(e) => setSampleSize(Math.max(2, Math.min(32, Number(e.target.value) || 8)))}
              />
            </div>
          </div>

          <div className="row" style={{ gap: 16, flexWrap: "wrap" }}>
            <div>
              <strong className="small">Cohorts:</strong>
              <div className="row" style={{ gap: 10, flexWrap: "wrap", marginTop: 4 }}>
                {data.cohorts.map((c) => (
                  <label key={c.cohort_id} className="small" style={{ display: "inline-flex", gap: 4 }}>
                    <input
                      type="checkbox"
                      checked={selectedCohorts.includes(c.cohort_id)}
                      onChange={() => toggleItem(selectedCohorts, setSelectedCohorts, c.cohort_id)}
                    />
                    {c.cohort_id}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <strong className="small">Agents:</strong>
              <div className="row" style={{ gap: 10, flexWrap: "wrap", marginTop: 4 }}>
                {data.agents.map((a) => (
                  <label key={a.agent_id} className="small" style={{ display: "inline-flex", gap: 4 }}>
                    <input
                      type="checkbox"
                      checked={selectedAgents.includes(a.agent_id)}
                      onChange={() => toggleItem(selectedAgents, setSelectedAgents, a.agent_id)}
                    />
                    {a.agent_id}
                  </label>
                ))}
              </div>
            </div>
          </div>

          <div className="row" style={{ gap: 8 }}>
            <button type="button" className="button primary" disabled={running} onClick={runPairedExperiment}>
              {running ? "Running paired evaluation..." : "Run Paired Experiment"}
            </button>
          </div>
        </div>
      </section>

      {activeExp ? (
        <section className="card stack" aria-labelledby="lab-results-h">
          <div className="card-head">
            <h2 id="lab-results-h">
              Paired Experiment Results · <code>{activeExp.experiment_id}</code>
            </h2>
            <Badge tone="info">SHA-256 {activeExp.spec_sha256.slice(0, 12)}</Badge>
          </div>

          <div className="tiles">
            <StatTile label="Cohorts" value={activeExp.comparison.cohorts_evaluated.join(" × ")} />
            <StatTile label="Agents" value={activeExp.comparison.agents_evaluated.join(", ")} />
            <StatTile
              label="Model Independence"
              value={activeExp.comparison.model_independence.correlated_agents_detected ? "Shared Backbone" : "Distinct"}
              sub={activeExp.comparison.model_independence.note}
            />
          </div>

          {Object.entries(activeExp.comparison.by_cohort).map(([cohortType, cData]) => (
            <div key={cohortType} className="stack" style={{ marginTop: 12 }}>
              <h3>
                Cohort <code>{cohortType}</code> ({cData.n_personas} personas)
              </h3>
              <div className="table-wrap">
                <table>
                  <caption>Per-engine summary and abstention separation inside {cohortType}.</caption>
                  <thead>
                    <tr>
                      <th>Agent</th>
                      <th className="num">Eligible</th>
                      <th className="num">Abstained</th>
                      <th>Option Counts</th>
                      <th className="num">Mean Latency (ms)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(cData.per_agent).map(([aid, aStats]) => (
                      <tr key={aid}>
                        <th>
                          <code>{aid}</code>
                        </th>
                        <td className="num">{fmtPct(aStats.eligible_rate, 0)}</td>
                        <td className="num">{fmtPct(aStats.abstention_rate, 1)}</td>
                        <td className="small">
                          {Object.entries(aStats.counts)
                            .map(([k, v]) => `${k}: ${v}`)
                            .join(" · ")}
                        </td>
                        <td className="num">{aStats.mean_latency_ms != null ? aStats.mean_latency_ms.toFixed(2) : "–"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {cData.pairwise_comparisons.length ? (
                <div className="table-wrap">
                  <table>
                    <caption>Type 1 Pairwise Inter-Engine Comparison within {cohortType}.</caption>
                    <thead>
                      <tr>
                        <th>Engine Pair</th>
                        <th className="num">Paired n</th>
                        <th className="num">Agreement</th>
                        <th className="num">Cohen&apos;s κ</th>
                        <th className="num">Dist TVD</th>
                        <th className="num">Dist JSD</th>
                      </tr>
                    </thead>
                    <tbody>
                      {cData.pairwise_comparisons.map((pw) => (
                        <tr key={`${pw.agent_a}:${pw.agent_b}`}>
                          <th>
                            <code>{pw.agent_a}</code> vs <code>{pw.agent_b}</code>
                          </th>
                          <td className="num">{fmtInt(pw.n_paired)}</td>
                          <td className="num">{pw.agreement_rate != null ? fmtPct(pw.agreement_rate, 1) : "–"}</td>
                          <td className="num">{pw.cohens_kappa != null ? pw.cohens_kappa.toFixed(3) : "–"}</td>
                          <td className="num">{pw.distribution_tvd.toFixed(4)}</td>
                          <td className="num">{pw.distribution_jsd.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </div>
          ))}

          {Object.keys(activeExp.comparison.cross_cohort_sensitivity).length ? (
            <div className="table-wrap">
              <table>
                <caption>Type 2 Cross-Cohort Sensitivity (same model evaluated across distinct cohorts).</caption>
                <thead>
                  <tr>
                    <th>Agent</th>
                    <th>Cohort Pair</th>
                    <th className="num">TVD</th>
                    <th className="num">JSD</th>
                    <th className="num">Abstention Diff (pp)</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(activeExp.comparison.cross_cohort_sensitivity).flatMap(([aid, rows]) =>
                    rows.map((r) => (
                      <tr key={`${aid}:${r.cohort_a}:${r.cohort_b}`}>
                        <th>
                          <code>{aid}</code>
                        </th>
                        <td className="small">
                          {r.cohort_a} vs {r.cohort_b}
                        </td>
                        <td className="num">{r.tvd.toFixed(4)}</td>
                        <td className="num">{r.jsd.toFixed(4)}</td>
                        <td className="num">{r.abstention_rate_diff_pp.toFixed(1)} pp</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
      ) : null}

      {data.recent_experiments.length ? (
        <section className="card stack" aria-labelledby="lab-hist-h">
          <h2 id="lab-hist-h">Persisted Lab Experiments</h2>
          <div className="table-wrap">
            <table>
              <caption>Auditable paired lab runs stored on disk.</caption>
              <thead>
                <tr>
                  <th>Experiment</th>
                  <th>Scenario</th>
                  <th>Agents</th>
                  <th className="num">Predictions</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_experiments.slice(0, 6).map((item) => (
                  <tr key={item.experiment_id}>
                    <th>
                      <code>{item.experiment_id}</code>
                    </th>
                    <td className="small">{item.scenario_id}</td>
                    <td className="small">{item.agents_evaluated.join(", ")}</td>
                    <td className="num">{fmtInt(item.n_predictions)}</td>
                    <td>
                      <button type="button" className="button small" onClick={() => loadStoredExperiment(item.experiment_id)}>
                        Inspect
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
