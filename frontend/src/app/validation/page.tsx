"use client";

import { useState } from "react";
import { AccuracyBenchmarks } from "@/components/national/AccuracyBenchmarks";
import { CalibrationWarning } from "@/components/national/Calibration";
import { Discrepancies } from "@/components/national/Discrepancies";
import { PopulationGate, useLabels } from "@/components/national/common";
import { Notice } from "@/components/Notices";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { StatTile } from "@/components/StatTile";
import { Badge } from "@/components/StatusBadge";
import {
  BehavioralGatesPanel,
  DemographicBacktestPanel,
  HeldoutValidationPanel,
  ProjectScorecardPanel,
} from "@/components/national/ValidationSuites";
import { MultiModelLabPanel } from "@/components/national/MultiModelLabPanel";
import { v2, type TableFit, type ValidationReport } from "@/lib/api/v2";
import { fmtInt, fmtPct, fmtPp } from "@/lib/format";
import { usePopulation } from "@/lib/population";
import { useApi } from "@/lib/useApi";

const STATUS: Record<string, { tone: "good" | "warn" | "crit" | "neutral" | "info"; label: string }> = {
  fit_by_construction: { tone: "good", label: "Fit by construction (calibrated)" },
  calibration_gap: { tone: "warn", label: "Calibration gap" },
  not_calibrated: { tone: "neutral", label: "Not calibrated" },
  partially_calibrated: { tone: "warn", label: "Calibrated in some provinces only" },
  within_sampling_noise: { tone: "good", label: "Records within sampling noise" },
  outside_sampling_noise: { tone: "crit", label: "Records outside sampling noise" },
  not_assessed_small_sample: { tone: "neutral", label: "Too few records to assess" },
  not_validated_regional_source: { tone: "neutral", label: "Regional source: not validated per province" },
};

function StatusBadge({ status }: { status?: string }) {
  if (!status) return null;
  const s = STATUS[status] ?? { tone: "neutral", label: status };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

function TableCard({ t, label }: { t: TableFit; label: (field: string, code: string) => string }) {
  if (!t.cells) return <div className="notice"><strong>{t.table_id}</strong> <StatusBadge status={t.status} /> <span className="small muted">{t.detail}</span></div>;
  const dims = t.table_id === "population_age_sex" ? ["age_group", "sex"] : t.table_id.includes("_age_sex") ? ["age_group", "sex", t.attribute ?? ""] :
    t.table_id.endsWith("_sex") ? ["sex", t.attribute ?? ""] : [t.attribute ?? ""];
  return (
    <div>
      <details>
        <summary>{t.table_id} <StatusBadge status={t.weighted_status} /> <StatusBadge status={t.record_status} />
          <span className="small muted"> · max |error| weighted {fmtPp(t.summary?.max_abs_pp_error_weighted)} · records {fmtPp(t.summary?.max_abs_pp_error_records)} · TVD records {t.summary?.tvd_records.toFixed(4)}</span></summary>
        <div className="details-body">
          {t.source ? <p className="small muted">Source {t.source.source_ids.join(", ")} · {t.source.geo_level} {t.source.geo_code} · year {t.source.year} · universe: {t.source.universe_note}
            {t.source_to_population_scale_by_sex && Object.values(t.source_to_population_scale_by_sex).some((x) => Math.abs(x - 1) > 1e-9)
              ? ` · scaled to the root universe per sex (${Object.entries(t.source_to_population_scale_by_sex).map(([k, x]) => `${k} ×${x.toFixed(4)}`).join(", ")})`
              : t.source_to_population_scale && Math.abs(t.source_to_population_scale - 1) > 1e-9 ? ` · scaled ×${t.source_to_population_scale.toFixed(4)} to the root universe` : ""}
            {t.evidence ? ` · evidence ${t.evidence}` : ""}</p> : <p className="small muted">{t.note}</p>}
          <div className="table-wrap"><table><caption>Shares are within each parent group (e.g. marital status within sex); z is the record share's deviation in binomial standard errors (threshold {t.summary?.record_z_threshold.toFixed(2)}).</caption>
            <thead><tr><th>Cell</th><th className="num">Source count</th><th className="num">Synthetic (weighted)</th><th className="num">Source share</th><th className="num">Synthetic share</th>
              <th className="num">Difference</th><th className="num">Records</th><th className="num">Record share</th><th className="num">z</th></tr></thead>
            <tbody>{t.cells.map((c) => (
              <tr key={c.cell.join("|")}><th>{c.cell.map((v, i) => label(dims[i] ?? "", v)).join(" · ")}</th><td className="num">{fmtInt(c.source_count)}</td>
                <td className="num">{fmtInt(c.synthetic_weighted_count)}</td><td className="num">{fmtPct(c.source_share, 2)}</td><td className="num">{fmtPct(c.synthetic_share, 2)}</td>
                <td className="num">{fmtPp(c.pp_error, 3)}</td><td className="num">{fmtInt(c.synthetic_records)}</td><td className="num">{fmtPct(c.record_share, 2)}</td>
                <td className="num">{c.record_z === null ? "–" : c.record_z.toFixed(2)}</td></tr>))}</tbody></table></div>
        </div>
      </details>
      {t.notes?.length ? <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>{t.notes.map((n) => <li key={n}>{n}</li>)}</ul> : null}
    </div>
  );
}

function Validation({ populationId }: { populationId: string }) {
  const [activeTab, setActiveTab] = useState<"source" | "accuracy" | "heldout" | "cqr" | "gates" | "scorecard" | "lab">("source");
  const { population: currentPopulation } = usePopulation();
  const [province, setProvince] = useState("");
  const labels = useLabels();
  const report = useApi(`v2:val:${populationId}`, (signal) => v2<ValidationReport>(`/populations/${populationId}/validation`, { signal }));
  if (activeTab === "source" && report.error) return <ErrorState error={report.error} onRetry={report.reload} what="validation" />;
  if (activeTab === "source" && !report.data) return <Loading what="validation report" />;
  const r = report.data;
  const scopes = r && province ? r.provinces.filter((p) => p.province_code === province) : [];
  const notImposed = (r?.calibration ?? []).flatMap((c) => (c.margins_not_calibrated ?? []).map((d) => ({ ...d, province_code: c.province_code })));
  const notImposedProvinces = new Set(notImposed.map((d) => d.province_code)).size;
  return (
    <div className="stack">
      <CalibrationWarning calibration={currentPopulation?.calibration} />
      <div className="row" role="tablist" aria-label="Validation views" style={{ gap: 8, flexWrap: "wrap" }}>
        <button type="button" role="tab" aria-selected={activeTab === "source"} className={activeTab === "source" ? "button primary" : "button"} onClick={() => setActiveTab("source")}>
          Source-Fit &amp; Joint Dependencies
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "accuracy"} className={activeTab === "accuracy" ? "button primary" : "button"} onClick={() => setActiveTab("accuracy")}>
          Empirical Benchmarks (LSS &amp; Vital)
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "heldout"} className={activeTab === "heldout" ? "button primary" : "button"} onClick={() => setActiveTab("heldout")}>
          Held-Out Validation
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "cqr"} className={activeTab === "cqr" ? "button primary" : "button"} onClick={() => setActiveTab("cqr")}>
          2024 → 2025 Demographic Backtest (CQR)
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "gates"} className={activeTab === "gates" ? "button primary" : "button"} onClick={() => setActiveTab("gates")}>
          Behavioral &amp; Calibration Gates
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "scorecard"} className={activeTab === "scorecard" ? "button primary" : "button"} onClick={() => setActiveTab("scorecard")}>
          Project Scorecard &amp; Pre-Registration
        </button>
        <button type="button" role="tab" aria-selected={activeTab === "lab"} className={activeTab === "lab" ? "button primary" : "button"} onClick={() => setActiveTab("lab")}>
          Multi-Model Lab (MatrAIx × TR)
        </button>
      </div>

      {activeTab === "accuracy" ? <AccuracyBenchmarks /> : null}

      {activeTab === "heldout" ? <HeldoutValidationPanel populationId={populationId} /> : null}
      {activeTab === "cqr" ? <DemographicBacktestPanel /> : null}
      {activeTab === "gates" ? <BehavioralGatesPanel /> : null}
      {activeTab === "scorecard" ? <ProjectScorecardPanel populationId={populationId} /> : null}
      {activeTab === "lab" ? <MultiModelLabPanel /> : null}

      {activeTab === "source" && r ? (
        <div className="stack">
          <Notice tone="info" title="Source-fit validation only.">{r.statement}</Notice>
          <div className="tiles">
            <StatTile label="Constraint violations" value={fmtInt(r.constraint_violations)} sub="Target: zero (any violation is a generator bug)" />
            <StatTile label="Provinces validated" value={`${r.national.province_count} / ${r.national.province_reference_count}`} sub="Provinces with records" />
            <StatTile label="Weight CV" value={r.weights.cv.toFixed(3)} sub={`Kish design effect ${r.weights.kish_design_effect.toFixed(3)}`} />
            <StatTile label="Margins not imposed" value={fmtInt(notImposed.length)}
              sub={notImposed.length ? `In ${notImposedProvinces} province${notImposedProvinces === 1 ? "" : "s"} with too few records; see table notes` : "Every control table was imposed on the weights"} />
            <StatTile label="Method" value={r.method_version} />
          </div>
          <div className="field" style={{ maxWidth: 320 }}><label htmlFor="val-scope">Scope</label>
            <select id="val-scope" value={province} onChange={(e) => setProvince(e.target.value)}>
              <option value="">Türkiye (covered provinces combined)</option>
              {r.provinces.map((p) => <option key={p.province_code} value={p.province_code}>{p.province_name}</option>)}
            </select></div>
          {!province ? (
            <section className="card stack" aria-labelledby="nat-h"><h2 id="nat-h">Covered provinces combined</h2>
              {r.national.note ? <Notice tone="warn">{r.national.note}</Notice> : null}
              {r.national.tables.map((t) => <TableCard key={t.table_id} t={t} label={labels} />)}</section>
          ) : scopes.map((s) => (
            <section key={s.province_code} className="card stack" aria-labelledby={`p-${s.province_code}`}>
              <h2 id={`p-${s.province_code}`}>{s.province_name} · {fmtInt(s.records)} records</h2>
              {s.tables.map((t) => <TableCard key={t.table_id} t={t} label={labels} />)}
              {s.fields_without_source.length ? <p className="small muted">Not validated (no source table): {s.fields_without_source.map((f) => f.field).join(", ")}.</p> : null}
              {s.cross_source_checks.length ? <div className="table-wrap"><table><caption>Cross-source checks</caption><thead><tr><th>Check</th><th className="num">Root table</th><th className="num">Other source</th><th>Result</th></tr></thead>
                <tbody>{s.cross_source_checks.map((c) => <tr key={c.name}><th>{c.name}<div className="small muted">{c.detail}</div></th><td className="num">{fmtInt(c.root_table)}</td><td className="num">{fmtInt(c.context)}</td>
                  <td>{c.passed ? <Badge tone="good" glyph="✓">Agree</Badge> : <Badge tone="crit" glyph="×">Differ by {fmtInt(c.difference)}</Badge>}</td></tr>)}</tbody></table></div> : null}
            </section>
          ))}
          <section className="card" aria-labelledby="con-h"><h2 id="con-h">Logical constraints</h2>
            <div className="table-wrap"><table><caption>Every rule runs on every record</caption><thead><tr><th>Rule</th><th>Description</th><th className="num">Checked</th><th className="num">Violations</th></tr></thead>
              <tbody>{r.constraints.map((c) => <tr key={c.rule_id}><th><code>{c.rule_id}</code></th><td className="small">{c.description}</td><td className="num">{fmtInt(c.checked)}</td>
                <td className="num">{c.violations ? <Badge tone="crit">{fmtInt(c.violations)}</Badge> : "0"}</td></tr>)}</tbody></table></div></section>
          {r.dependency_validation ? (
            <section className="card stack" aria-labelledby="dep-h">
              <div className="card-head" style={{ marginBottom: 0 }}>
                <h2 id="dep-h">Joint dependency &amp; structural checks</h2>
                <Badge tone={r.dependency_validation.overall_status === "pass" ? "good" : r.dependency_validation.overall_status === "fail" ? "warn" : "neutral"}>
                  {r.dependency_validation.validator_version} · {r.dependency_validation.overall_status}
                </Badge>
              </div>
              <p className="small muted" style={{ margin: 0 }}>{r.dependency_validation.summary_reason}</p>
              <div className="table-wrap">
                <table>
                  <caption>Joint checks evaluate age × marital priors (national proxy) and structural gates without inventing unobserved empirical tables.</caption>
                  <thead><tr><th>Check</th><th>Scope</th><th>Status</th><th className="num">Evaluated</th><th className="num">TVD (records)</th><th>Findings</th></tr></thead>
                  <tbody>
                    {[...r.dependency_validation.supported_joint_checks, ...r.dependency_validation.unverified_relationships].map((chk) => (
                      <tr key={chk.check_id}>
                        <th><code>{chk.check_id}</code><div className="small muted">{chk.name}</div></th>
                        <td className="small">{chk.scope_label}</td>
                        <td><Badge tone={chk.status === "pass" ? "good" : chk.status === "fail" ? "warn" : "neutral"}>{chk.status}</Badge></td>
                        <td className="num">{fmtInt(chk.evaluated_records)}</td>
                        <td className="num">{chk.overall_tvd_records != null ? chk.overall_tvd_records.toFixed(4) : "–"}</td>
                        <td className="small">{chk.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Discrepancies flags={r.dependency_validation.documented_discrepancies} />
            </section>
          ) : null}
          <section className="card" aria-labelledby="tol-h"><h2 id="tol-h">Configured tolerances and methodology</h2>
            <dl className="kv">{Object.entries(r.tolerances).map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt><code>{k}</code> = {String(v)}</dt><dd className="small">{r.tolerance_justification[k]}</dd></div>)}</dl>
            <p className="small muted">Not validated here: {r.not_validated.join(" ")}</p>
          </section>
        </div>
      ) : null}
    </div>
  );
}

export default function ValidationPage() {
  return (
    <>
      <PageHeader title="Validation">How accurate is SocietyTwin against official data it was not fitted to, and does a population reproduce the tables it was generated from? Held-out accuracy and source fit are reported separately.</PageHeader>
      <AccuracyBenchmarks />
      <h2 style={{ marginTop: 24 }}>Source fit of the selected population</h2>
      <PopulationGate what="validation">{(id) => <Validation populationId={id} />}</PopulationGate>
    </>
  );
}
