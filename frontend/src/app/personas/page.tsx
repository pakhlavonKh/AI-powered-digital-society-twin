"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { PopulationGate } from "@/components/national/common";
import { Notice, SyntheticNotice } from "@/components/Notices";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, ErrorState, Loading } from "@/components/States";
import { Badge } from "@/components/StatusBadge";
import { v2, type Cohort, type MasterPersonaSchemaCatalog, type SamplePersonas } from "@/lib/api/v2";
import { fmtInt } from "@/lib/format";
import { useLinkPop, withPop } from "@/lib/population";
import { useApi } from "@/lib/useApi";

const CORE_CARD_FIELDS: [string, string][] = [
  ["province_name", "Province"],
  ["age_group", "Age group"],
  ["sex", "Sex"],
  ["marital_status", "Marital status"],
  ["education_level", "Education"],
];

function SamplePicker({ value, onChange, pop }: { value: string | null; onChange: (id: string) => void; pop: string | null }) {
  const cohorts = useApi("v2:cohorts", (signal) => v2<{ items: Cohort[] }>("/cohorts", { signal }));
  const options = cohorts.data?.items.flatMap((c) => c.samples.map((s) => ({ id: s.sample_id, label: `${c.name} · ${s.config.method} · n=${s.selected} · seed ${s.config.seed}` }))) ?? [];
  if (cohorts.data && options.length === 0) return <EmptyState title="No cohort samples yet.">Draw a seeded sample on the <Link href={withPop("/cohorts", pop)}>Cohorts</Link> page; its members become personas here.</EmptyState>;
  return (
    <div className="field"><label htmlFor="sample-pick">Cohort sample</label>
      <select id="sample-pick" value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose a sample…</option>
        {options.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
      </select></div>
  );
}

function SchemaOverviewBar() {
  const schema = useApi("v2:persona-schema", (signal) => v2<MasterPersonaSchemaCatalog>("/personas/schema", { signal }));
  if (!schema.data) return null;
  const s = schema.data;
  return (
    <section className="card" aria-label="Master persona parameter schema">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <div>
          <strong>4-Layer Master Persona Schema (<code>{s.schema_version}</code>)</strong>
          <div className="small muted">
            Grounded across 41 TÜİK provincial &amp; Ankara 25-district datasets · KVKK Art. 6 compliant · Domain-sliced prompts avoid dilution
          </div>
        </div>
        <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
          <Badge tone="good" glyph="∑">{s.total_parameters} Total Parameters</Badge>
          <Badge tone="neutral" glyph="1">Core: {s.layer_counts.core}</Badge>
          <Badge tone="neutral" glyph="2">Behavior: {s.layer_counts.behavior}</Badge>
          <Badge tone="neutral" glyph="3">Overlay: {s.layer_counts.overlay}</Badge>
          <Badge tone="neutral" glyph="4">Context: {s.layer_counts.context}</Badge>
        </div>
      </div>
    </section>
  );
}

function Personas() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const pop = useLinkPop();
  const sampleId = params.get("sample");
  const [page, setPage] = useState(0);
  useEffect(() => { setPage(0); }, [sampleId, pop]);
  const data = useApi(sampleId ? `v2:sp:${sampleId}:${page}` : null, (signal) => v2<SamplePersonas>(`/samples/${sampleId}/personas`, { query: { offset: page * 24, limit: 24 }, signal }));
  return (
    <div className="stack">
      <SchemaOverviewBar />
      <section className="card"><SamplePicker value={sampleId} pop={pop} onChange={(id) => { setPage(0); const n = new URLSearchParams(params.toString()); n.set("sample", id); router.replace(`${pathname}?${n}`); }} /></section>
      <Notice tone="info" title="Synthetic record ≠ persona ≠ AI agent.">A <strong>synthetic record</strong> is a row of the population. A <strong>persona</strong> combines the deterministic core record with 4-layer TÜİK enrichment (84 parameters across demography, household/dwelling, mobility/consumption, wellbeing, and local context), sliced to the relevant domain for an experiment. An <strong>AI agent</strong> exists only while an experiment runs the persona.</Notice>
      {data.error ? <ErrorState error={data.error} onRetry={data.reload} /> : null}
      {sampleId && data.loading && !data.data ? <Loading what="personas" /> : null}
      {data.data ? (
        <>
          <p className="small muted">
            {fmtInt(data.data.total)} personas in this sample · core template {data.data.template_version}
            {data.data.master_schema ? ` · master enrichment ${data.data.master_schema.schema_version} (${data.data.master_schema.total_parameters} parameters)` : ""}
          </p>
          <div className="persona-cards">
            {data.data.items.map((p) => {
              const mh = p.master_highlights;
              return (
                <article className="card persona-card2" key={p.synthetic_id}>
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <h3>{p.synthetic_id}</h3>
                    <div className="row" style={{ gap: 6 }}>
                      {p.master_total_parameters ? (
                        <Badge tone="neutral" glyph="★">{p.master_populated_parameters}/{p.master_total_parameters} params</Badge>
                      ) : null}
                      {p.eligibility.adult ? <Badge tone="good" glyph="✓">Adult</Badge> : <Badge tone="warn" glyph="!">Under 18</Badge>}
                    </div>
                  </div>
                  <dl className="kv">
                    {CORE_CARD_FIELDS.map(([f, l]) => <div key={f} style={{ display: "contents" }}><dt>{l}</dt><dd>{p.attributes[f] ?? "Not available"}</dd></div>)}
                    {mh ? (
                      <>
                        <dt>District / Area</dt><dd>{mh.district_or_settlement}</dd>
                        <dt>SES &amp; Income</dt><dd>{mh.ses_tier} · {mh.income_quintile}</dd>
                        <dt>Role / Work</dt><dd>{mh.occupation_or_role}</dd>
                        <dt>Household</dt><dd>{mh.household}</dd>
                        <dt>Mobility</dt><dd>{mh.primary_commute} ({mh.car_ownership})</dd>
                        <dt>Wellbeing</dt><dd>{mh.life_satisfaction}</dd>
                      </>
                    ) : (
                      <>
                        <dt>Labour status</dt><dd>{p.attributes.labour_status ?? "Not available"}</dd>
                        <dt>Core model sees</dt><dd>{Object.keys(p.model_visible).length} fields</dd>
                      </>
                    )}
                  </dl>
                  <div className="row">
                    <Link className="button small" href={withPop(`/personas/${p.synthetic_id}`, pop)}>View 84-param profile</Link>
                    <Link className="button small" href={withPop("/experiments/new", pop)}>Run in experiment</Link>
                  </div>
                </article>
              );
            })}
          </div>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="button small" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Previous</button>
            <button type="button" className="button small" disabled={(page + 1) * 24 >= data.data.total} onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </>
      ) : null}
    </div>
  );
}

export default function PersonasPage() {
  return (
    <>
      <PageHeader title="Persona Explorer">84-parameter, 4-layer Turkish personas grounded in 41 TÜİK provincial and Ankara 25-district datasets.</PageHeader>
      <SyntheticNotice kind="population" />
      <PopulationGate what="personas">{() => <Personas />}</PopulationGate>
    </>
  );
}
