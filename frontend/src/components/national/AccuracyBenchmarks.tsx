"use client";

import { Notice } from "@/components/Notices";
import { ErrorState, Loading } from "@/components/States";
import { Badge } from "@/components/StatusBadge";
import { v2 } from "@/lib/api/v2";
import { useApi } from "@/lib/useApi";

// ------------------------------------------------------------------------------------------------ types (report v1)
type Agg = { mean: number; min: number; max: number; n: number } | null;
type RoleRow = Record<string, Agg>;
type SizeRow = { seeds: number; dev_2024: RoleRow; final_2025: RoleRow };
type MaritalCell = { sex: string; band: string; reference: Record<string, number>; synthetic: Record<string, number>; tvd: number };
type PopBlock = {
  age_seed: { calibration_year: number; dataset: string; seed_sha256: string } | null;
  by_size: Record<string, SizeRow>;
  reference_cramers_v?: Record<string, { reference: number; synthetic: number }>;
  example_marital_cells: MaritalCell[];
};
type Spread = { mean: number; "split_p2.5": number; "split_p97.5": number } | null;
type SurveyBlock = {
  summary: Record<string, Record<string, Spread>>;
  paired: Record<string, { point: number; ci95: [number, number]; n_clusters: number }>;
  conformal: { coverage_mean: number; "coverage_split_p2.5": number; "coverage_split_p97.5": number; mean_width_pp: number; nominal: number } | null;
  n_splits: number;
  reference: string;
};
type HybridResult = {
  personas: number;
  splits: number;
  summary: Record<string, Record<string, Spread>>;
  bootstrap_interval_check_split0: { coverage_first_option: number | null; mean_width_first_option_pp: number | null };
  gate_adoption?: Record<string, { hybrid: number; baseline: number }>;
};
export type EmpiricalHandoverAudit = {
  schema_version?: string;
  status: "available" | "unavailable";
  generated_at: string;
  checksums?: { passed?: boolean; verified_count?: number; total_entries?: number };
  osym_ruleset?: { ruleset_id: string; osym_verified: boolean; rule_fidelity: string; tie_order: string } | null;
  datasets?: Record<string, Record<string, unknown>>;
  non_equivalence_disclosures?: string[];
};

export type AccuracyReport =
  | { status: "unavailable"; reason: string; empirical_handover?: EmpiricalHandoverAudit }
  | {
      status: "available";
      generated_at: string;
      configuration: { sizes: number[]; seeds: number[]; n_splits: number; hybrid_sizes: number[] };
      evidence_vocabulary: Record<string, string>;
      data_roles: Record<string, string[]>;
      targets: Record<string, number>;
      metric_definitions: Record<string, string>;
      population: Record<string, PopBlock>;
      survey_final: Record<string, SurveyBlock>;
      survey_development: Record<string, Record<string, { mae_pp: number; rmse_pp: number; pearson: number | null; skill_vs_national: number; share_item_splits_beating_national: number }>>;
      hybrid: { results: Record<string, HybridResult>; evidence_labels: Record<string, string> } | null;
      unavailable: { item: string; reason: string }[];
      empirical_handover?: EmpiricalHandoverAudit;
    };

// ------------------------------------------------------------------------------------------------ helpers
const EVIDENCE: Record<string, { tone: "good" | "info" | "warn" | "neutral" | "crit"; label: string }> = {
  measured: { tone: "good", label: "Measured" },
  estimated: { tone: "info", label: "Estimated" },
  hypothetical_simulation: { tone: "warn", label: "Hypothetical simulation" },
  stub_placeholder: { tone: "neutral", label: "Stub placeholder" },
  unavailable: { tone: "crit", label: "Unavailable" },
};

export function EvidenceBadge({ kind }: { kind: keyof typeof EVIDENCE }) {
  const e = EVIDENCE[kind];
  return <Badge tone={e.tone}>{e.label}</Badge>;
}

const f = (x: number | null | undefined, d = 3) => (x === null || x === undefined || Number.isNaN(x) ? "–" : x.toFixed(d));
const pct = (x: number | null | undefined, d = 1) => (x === null || x === undefined ? "–" : `${(100 * x).toFixed(d)}%`);
type Fmt = (x: number) => string;
const range = (a: Agg, d: number | Fmt = 3) => {
  const g: Fmt = typeof d === "number" ? (x) => f(x, d) : d;
  return !a ? "–" : a.n > 1 && a.min !== a.max ? `${g(a.mean)} (${g(a.min)}–${g(a.max)})` : a.n > 1 ? `${g(a.mean)} (all seeds)` : g(a.mean);
};
const pct2: Fmt = (x) => `${(100 * x).toFixed(2)}%`;
const spread = (s: Spread | undefined, d = 3) => (!s ? "–" : `${f(s.mean, d)} [${f(s["split_p2.5"], d)}, ${f(s["split_p97.5"], d)}]`);

function Bars({ rows, target, max }: { rows: { label: string; value: number | null }[]; target?: number; max: number }) {
  return (
    <div className="accuracy-bars" role="img" aria-label={rows.map((r) => `${r.label}: ${f(r.value)}`).join("; ")}>
      {rows.map((r) => (
        <div key={r.label} className="accuracy-bar-row">
          <span className="small">{r.label}</span>
          <span className="accuracy-bar-track">
            <span className="accuracy-bar-fill" style={{ width: `${Math.min(100, (100 * (r.value ?? 0)) / max)}%` }} />
            {target !== undefined ? <span className="accuracy-bar-target" style={{ left: `${(100 * target) / max}%` }} title={`Target ${target}`} /> : null}
          </span>
          <span className="small num">{f(r.value)}</span>
        </div>
      ))}
      {target !== undefined ? <span className="small muted">Vertical mark: research target {target} (aspirational, not a pass/fail gate).</span> : null}
    </div>
  );
}

const METHOD_LABEL: Record<string, string> = {
  M0_uniform: "M0 uniform random",
  M1_national_average: "M1 national average",
  M1s_national_by_sex: "M1s national average by sex",
  M2_demographic: "M2 demographic model (ridge)",
};

// ------------------------------------------------------------------------------------------------ sections
function PopulationSection({ r }: { r: Extract<AccuracyReport, { status: "available" }> }) {
  const before = r.population.before_flat_seed;
  const after = r.population.after_age_seeds;
  const size = String(Math.max(...r.configuration.sizes));
  const b = before?.by_size[size]?.final_2025;
  const a = after?.by_size[size]?.final_2025;
  const rows: [string, string, number | null, number | Fmt, string][] = [
    ["Marital status × age TVD (Eurostat/TÜİK 2025)", "marital_tvd", r.targets.marital_tvd, 3, "lower is better"],
    ["Education × age TVD, raw (LFS 2025)", "education_tvd", r.targets.education_tvd, 3, "includes register–LFS level gap"],
    ["Education × age TVD, level-adjusted", "education_tvd_level_adjusted", r.targets.education_tvd, 3, "age structure only (diagnostic)"],
    ["Cramér's V age–marital, women (reference " + f(before?.reference_cramers_v?.female?.reference) + ")", "cramers_v_female", null, 3, "closer to reference is better"],
    ["Impossible persona cards (register-zero cells)", "impossible_personas", r.targets.impossible_personas, 0, "count"],
    ["Implausible cards (< 0.1% of that age)", "implausible_share_0_1pct", null, pct2, "share of adult records"],
    ["Age at first marriage, province r (women)", "first_marriage_r_female", null, 2, "independent TÜİK 2025"],
    ["Age at first marriage, mean bias years (women)", "first_marriage_bias_female", null, 1, "independent TÜİK 2025"],
    ["Age at first marriage, province r (men)", "first_marriage_r_male", null, 2, "independent TÜİK 2025"],
    ["Years of schooling 25+, province r (women)", "schooling_r_female", null, 2, "assumed durations; correlation only"],
  ];
  return (
    <section className="card stack" aria-labelledby="acc-pop-h">
      <div className="card-head" style={{ marginBottom: 0 }}><h2 id="acc-pop-h">Population accuracy against held-out official data</h2><EvidenceBadge kind="measured" /></div>
      <p className="small muted" style={{ margin: 0 }}>
        Before = flat IPF seed (former generator: marital status and education independent of age within sex). After = national age × sex seed
        {after?.age_seed ? ` (Eurostat ${after.age_seed.dataset}, calibration year ${after.age_seed.calibration_year})` : ""}, fitted to the same province margins.
        Final-evaluation data (2025) were never used to build the seed. {size} records, mean over {before?.by_size[size]?.seeds ?? "–"} seeds (range in brackets).
      </p>
      {b && a ? (
        <Bars max={0.35} target={r.targets.marital_tvd} rows={[
          { label: "Marital × age · before", value: b.marital_tvd?.mean ?? null }, { label: "Marital × age · after", value: a.marital_tvd?.mean ?? null },
          { label: "Education × age · before", value: b.education_tvd?.mean ?? null }, { label: "Education × age · after", value: a.education_tvd?.mean ?? null },
        ]} />
      ) : null}
      <div className="table-wrap"><table>
        <caption>Final evaluation (2025). Values are means over seeds; ranges show seed-to-seed variation (reproducibility).</caption>
        <thead><tr><th>Metric</th><th className="num">Before</th><th className="num">After</th><th className="num">Target</th><th>Note</th></tr></thead>
        <tbody>{rows.map(([label, key, target, digits, note]) => (
          <tr key={key}><th>{label}</th><td className="num">{range(b?.[key] ?? null, digits)}</td><td className="num">{range(a?.[key] ?? null, digits)}</td>
            <td className="num">{target === null ? "–" : target}</td><td className="small muted">{note}</td></tr>))}</tbody>
      </table></div>
      <details><summary>Sample size and development-year results</summary>
        <div className="table-wrap"><table><caption>Marital × age TVD by build size (after), development 2024 vs final 2025</caption>
          <thead><tr><th>Records</th><th className="num">Seeds</th><th className="num">Dev 2024</th><th className="num">Final 2025</th><th className="num">Education raw (final)</th></tr></thead>
          <tbody>{Object.entries(after?.by_size ?? {}).map(([n, row]) => (
            <tr key={n}><th>{Number(n).toLocaleString("en-US")}</th><td className="num">{row.seeds}</td><td className="num">{range(row.dev_2024.marital_tvd)}</td>
              <td className="num">{range(row.final_2025.marital_tvd)}</td><td className="num">{range(row.final_2025.education_tvd)}</td></tr>))}</tbody></table></div>
      </details>
      {after?.example_marital_cells?.length ? (
        <details><summary>Example cells: married share by age (register vs synthetic)</summary>
          <div className="table-wrap"><table><caption>Share married, final 2025, largest build, seed 1</caption>
            <thead><tr><th>Sex · age</th><th className="num">Register</th><th className="num">Before</th><th className="num">After</th></tr></thead>
            <tbody>{after.example_marital_cells.map((c) => {
              const old = before?.example_marital_cells.find((x) => x.sex === c.sex && x.band === c.band);
              return <tr key={c.sex + c.band}><th>{c.sex} · {c.band}</th><td className="num">{pct(c.reference.married)}</td>
                <td className="num">{pct(old?.synthetic.married)}</td><td className="num">{pct(c.synthetic.married)}</td></tr>;
            })}</tbody></table></div>
        </details>
      ) : null}
    </section>
  );
}

function SurveySection({ r }: { r: Extract<AccuracyReport, { status: "available" }> }) {
  const s = r.survey_final.after_age_seeds ?? r.survey_final.before_flat_seed;
  const sb = r.survey_final.before_flat_seed;
  if (!s) return null;
  const methods = Object.keys(METHOD_LABEL).filter((m) => s.summary[m]);
  return (
    <section className="card stack" aria-labelledby="acc-survey-h">
      <div className="card-head" style={{ marginBottom: 0 }}><h2 id="acc-survey-h">Survey response accuracy: statistical baselines</h2><EvidenceBadge kind="measured" /></div>
      <p className="small muted" style={{ margin: 0 }}>
        Ground truth: TÜİK Life Satisfaction Survey 2013, happiness (happy / neutral / unhappy) by province × sex. Baselines are fitted on half of the
        provinces (stratified by region) and scored on the other half; {s.n_splits} random splits (2.5–97.5% of splits in brackets).
        AI persona accuracy is <strong>not established</strong>: no real-model run exists.
      </p>
      <div className="table-wrap"><table>
        <caption>Final test, held-out provinces. TVD/MAE per province × sex cell; r = correlation of the happy share across cells.</caption>
        <thead><tr><th>Method</th><th className="num">TVD</th><th className="num">MAE (pp)</th><th className="num">JSD</th><th className="num">Overlap</th><th className="num">r</th><th className="num">Skill vs M1s</th><th className="num">National TVD</th></tr></thead>
        <tbody>{methods.map((m) => (
          <tr key={m}><th>{METHOD_LABEL[m]}</th><td className="num">{spread(s.summary[m].mean_tvd)}</td><td className="num">{f(s.summary[m].mean_mae_pp?.mean, 2)}</td>
            <td className="num">{f(s.summary[m].mean_jsd?.mean, 4)}</td><td className="num">{f(s.summary[m].mean_overlap?.mean, 3)}</td>
            <td className="num">{f(s.summary[m].first_category_pearson?.mean, 2)}</td><td className="num">{f(s.summary[m].skill_vs_reference?.mean, 3)}</td>
            <td className="num">{f(s.summary[m].national_tvd?.mean, 4)}</td></tr>))}
          {sb?.summary.M2_demographic ? <tr><th>M2 with features from the former (flat-seed) population</th><td className="num">{spread(sb.summary.M2_demographic.mean_tvd)}</td>
            <td className="num">{f(sb.summary.M2_demographic.mean_mae_pp?.mean, 2)}</td><td colSpan={5} className="small muted">Population fix vs survey baseline (before/after)</td></tr> : null}
        </tbody></table></div>
      {s.paired.M2_demographic ? (
        <p className="small">Paired difference M2 − M1s in cell TVD (split 0, province-cluster bootstrap): {f(s.paired.M2_demographic.point, 4)} [95% CI {f(s.paired.M2_demographic.ci95[0], 4)}, {f(s.paired.M2_demographic.ci95[1], 4)}], {s.paired.M2_demographic.n_clusters} provinces.</p>
      ) : null}
      {s.conformal ? (
        <Notice tone="info" title="Prediction intervals (split conformal, M2 happy share).">
          Nominal {pct(s.conformal.nominal, 0)}; measured coverage of real held-out values {pct(s.conformal.coverage_mean)} (splits {pct(s.conformal["coverage_split_p2.5"])}–{pct(s.conformal["coverage_split_p97.5"])}),
          mean width {f(s.conformal.mean_width_pp, 1)} pp. These intervals include model error. A 95% interval is not 95% accuracy.
        </Notice>
      ) : null}
      <details><summary>Development set: 16 service-satisfaction items (used for design choices only)</summary>
        <div className="table-wrap"><table><caption>Province share satisfied; mean over items and splits</caption>
          <thead><tr><th>Method</th><th className="num">MAE (pp)</th><th className="num">RMSE (pp)</th><th className="num">r</th><th className="num">Skill vs national</th><th className="num">Item-splits beating national</th></tr></thead>
          <tbody>{Object.entries(r.survey_development.after_age_seeds ?? r.survey_development.before_flat_seed ?? {}).map(([m, v]) => (
            <tr key={m}><th>{METHOD_LABEL[m] ?? m}</th><td className="num">{f(v.mae_pp, 2)}</td><td className="num">{f(v.rmse_pp, 2)}</td><td className="num">{f(v.pearson, 2)}</td>
              <td className="num">{f(v.skill_vs_national, 3)}</td><td className="num">{pct(v.share_item_splits_beating_national)}</td></tr>))}</tbody></table></div>
      </details>
    </section>
  );
}

const SOURCE_LABEL: Record<string, string> = {
  stub_placeholder: "Stub backend (hash, not a model)",
  hypothetical_oracle: "Hypothetical: personas answer from the true distribution",
  hypothetical_demographic_only: "Hypothetical: personas carry only demographic signal",
};
const ESTIMATOR_LABEL: Record<string, string> = {
  direct: "Direct persona share", hybrid: "Hybrid MRP", hybrid_plus_M2: "Hybrid MRP + M2 (level-anchored)",
  gated: "Gated: hybrid only if it beats M2 on development provinces",
};

function HybridSection({ r }: { r: Extract<AccuracyReport, { status: "available" }> }) {
  if (!r.hybrid) return null;
  return (
    <section className="card stack" aria-labelledby="acc-hyb-h">
      <div className="card-head" style={{ marginBottom: 0 }}><h2 id="acc-hyb-h">Hybrid estimator: can persona responses add value?</h2>
        <span className="row"><EvidenceBadge kind="hypothetical_simulation" /><EvidenceBadge kind="stub_placeholder" /></span></div>
      <Notice tone="warn" title="No AI results here.">Rows are either the offline stub or simulations under a stated assumption. They show what the estimator can recover,
        not what AI personas achieve. Real-model accuracy: <strong>unavailable</strong> until an approved, pre-registered run.</Notice>
      {Object.values(r.hybrid.results).map((h) => {
        const m2 = h.summary.M2_demographic?.tvd;
        return (
          <div key={h.personas} className="table-wrap"><table>
            <caption>{h.personas.toLocaleString("en-US")} personas · held-out provinces · {h.splits} splits · reference M2 TVD {spread(m2)}</caption>
            <thead><tr><th>Response source</th><th>Estimator</th><th className="num">TVD</th><th className="num">MAE (pp)</th><th className="num">Cells covered</th></tr></thead>
            <tbody>{Object.entries(h.summary).filter(([k]) => k.includes("|")).map(([k, v]) => {
              const [src, e] = k.split("|");
              return <tr key={k}><th className="small">{SOURCE_LABEL[src] ?? src}</th><td className="small">{ESTIMATOR_LABEL[e] ?? e}</td>
                <td className="num">{spread(v.tvd)}</td><td className="num">{f(v.mae_pp?.mean, 2)}</td><td className="num">{pct(v.coverage?.mean, 0)}</td></tr>;
            })}</tbody></table>
            {h.gate_adoption ? (
              <p className="small">Gate decisions over {h.splits} splits: {Object.entries(h.gate_adoption).map(([src, g]) =>
                `${SOURCE_LABEL[src] ?? src}: hybrid adopted ${g.hybrid}, baseline kept ${g.baseline}`).join(" · ")}.</p>
            ) : null}
            {h.bootstrap_interval_check_split0.coverage_first_option !== null ? (
              <p className="small muted">Persona-bootstrap 95% intervals (sampling of synthetic personas only) covered the real happy share in {pct(h.bootstrap_interval_check_split0.coverage_first_option)} of
                cells (width {f(h.bootstrap_interval_check_split0.mean_width_first_option_pp, 1)} pp): they describe sampling uncertainty about the synthetic estimate, not uncertainty about reality.</p>
            ) : null}
          </div>
        );
      })}
    </section>
  );
}

function EmpiricalHandoverCard({ emp }: { emp?: EmpiricalHandoverAudit }) {
  if (!emp || emp.status !== "available" || !emp.datasets) return null;
  const rows = Object.entries(emp.datasets);
  return (
    <section className="card stack" aria-labelledby="acc-emp-h">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <h2 id="acc-emp-h">Staged Empirical Handover Assets (KVKK-Safe &amp; Non-Equivalence Audited)</h2>
        <EvidenceBadge kind="measured" />
      </div>
      <p className="small muted">
        Checksums: {emp.checksums?.passed ? `Verified (${emp.checksums.verified_count}/${emp.checksums.total_entries})` : "Unverified"}
        {emp.osym_ruleset ? ` · ÖSYM Ruleset: ${emp.osym_ruleset.ruleset_id} (verified=${String(emp.osym_ruleset.osym_verified)}, tie=${emp.osym_ruleset.tie_order})` : ""}
      </p>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Dataset</th><th>Summary metrics</th></tr></thead>
          <tbody>
            {rows.map(([name, info]) => (
              <tr key={name}>
                <th><code>{name}</code></th>
                <td className="small"><code>{JSON.stringify(info)}</code></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {emp.non_equivalence_disclosures?.length ? (
        <ul className="small muted">{emp.non_equivalence_disclosures.map((d) => <li key={d}>{d}</li>)}</ul>
      ) : null}
    </section>
  );
}

export function AccuracyBenchmarks() {
  const state = useApi("v2:accuracy", (signal) => v2<AccuracyReport>("/validation/accuracy", { signal }));
  if (state.error) return <ErrorState error={state.error} onRetry={state.reload} what="accuracy benchmarks" />;
  if (!state.data) return <Loading what="accuracy benchmarks" />;
  const r = state.data;
  if (r.status !== "available") {
    return (
      <div className="stack">
        <section className="card stack" aria-labelledby="acc-h"><div className="card-head" style={{ marginBottom: 0 }}><h2 id="acc-h">Accuracy benchmarks</h2><EvidenceBadge kind="unavailable" /></div>
          <p className="small">{r.reason}</p></section>
        <EmpiricalHandoverCard emp={r.empirical_handover} />
      </div>
    );
  }
  return (
    <div className="stack">
      <Notice tone="info" title="Accuracy benchmarks (held-out data).">
        Generated {r.generated_at}. There is no single overall accuracy percentage: each metric answers a different question and is shown with its
        evidence type, data role and uncertainty. Targets are research aims, not results.
        <span className="row" style={{ marginTop: 6 }}>{Object.keys(EVIDENCE).map((k) => <EvidenceBadge key={k} kind={k as keyof typeof EVIDENCE} />)}</span>
      </Notice>
      <PopulationSection r={r} />
      <SurveySection r={r} />
      <HybridSection r={r} />
      <EmpiricalHandoverCard emp={r.empirical_handover} />
      <section className="card stack" aria-labelledby="acc-prov-h"><h2 id="acc-prov-h">Data roles, provenance and limitations</h2>
        <dl className="kv">{Object.entries(r.data_roles).map(([role, items]) => (
          <div key={role} style={{ display: "contents" }}><dt>{role.replace(/_/g, " ")}</dt><dd className="small">{items.join(" · ")}</dd></div>))}</dl>
        <ul className="small">{r.unavailable.map((u) => <li key={u.item}><EvidenceBadge kind="unavailable" /> <strong>{u.item}</strong>: {u.reason}</li>)}</ul>
        <details><summary>Metric definitions</summary><dl className="kv">{Object.entries(r.metric_definitions).map(([k, v]) => (
          <div key={k} style={{ display: "contents" }}><dt><code>{k}</code></dt><dd className="small">{v}</dd></div>))}</dl></details>
      </section>
    </div>
  );
}
