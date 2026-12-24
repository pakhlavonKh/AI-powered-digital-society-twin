"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { EvidenceBadge, PopulationGate } from "@/components/national/common";
import { Notice } from "@/components/Notices";
import { PageHeader } from "@/components/PageHeader";
import { ErrorState, Loading } from "@/components/States";
import { Badge } from "@/components/StatusBadge";
import {
  v2,
  type MasterPersonaAttribute,
  type MasterPersonaLayer,
  type MasterPersonaProfile,
  type PersonaAttribute,
  type RecordDetail,
} from "@/lib/api/v2";
import { fmtInt } from "@/lib/format";
import { useLinkPop, withPop } from "@/lib/population";
import { useApi } from "@/lib/useApi";

const CORE_GROUPS: [string, string[]][] = [
  ["Identity and province", ["province_name", "reference_year"]],
  ["Demographics", ["age_group", "age", "sex", "marital_status"]],
  ["Household", ["household_size_class", "household_type", "urbanicity"]],
  ["Socioeconomic", ["education_level", "labour_status"]],
];
const STATUS_TEXT: Record<PersonaAttribute["status"], string> = {
  visible: "Model-visible",
  hidden: "Hidden from model",
  unavailable: "Not available",
  not_applicable: "Not applicable",
};
const MASTER_STATUS_TEXT: Record<MasterPersonaAttribute["status"], string> = {
  available: "Grounded",
  hidden: "Hidden (band-sampled)",
  unavailable: "Not available",
  not_applicable: "Not applicable",
};
const EXPENDITURE_LABELS: [keyof MasterPersonaProfile["expenditure_shares"], string][] = [
  ["food", "Food & non-alcoholic beverages"],
  ["housing_and_energy", "Housing, rent & residential energy"],
  ["transport", "Transport, fuel & public transit"],
  ["recreation_and_other", "Health, culture, education & other"],
  ["restaurant_and_hotel", "Restaurants & hospitality"],
  ["clothing", "Clothing & footwear"],
  ["communication", "Telecom & broadband"],
];

function MasterLayersSection({ master }: { master: MasterPersonaProfile }) {
  const [activeLayer, setActiveLayer] = useState<"all" | MasterPersonaLayer>("all");
  const [selectedDomain, setSelectedDomain] = useState<string>("transit_mobility");

  const visibleLayers: MasterPersonaLayer[] =
    activeLayer === "all" ? ["core", "behavior", "overlay", "context"] : [activeLayer];

  return (
    <section className="stack" aria-label="4-layer 84-parameter master persona profile">
      <section className="card">
        <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 10 }}>
          <div>
            <h2 style={{ margin: 0 }}>4-Layer Master Persona Profile (<code>{master.schema_version}</code>)</h2>
            <p className="small muted" style={{ margin: "4px 0 0" }}>
              {master.populated_parameters} of {master.total_parameters} parameters populated from 41 TÜİK provincial &amp; Ankara 25-district tables.
              {master.district_name ? ` Anchored to ${master.district_name} district, ${master.province_name}.` : ""}
            </p>
          </div>
          <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
            <button
              type="button"
              className={`button small${activeLayer === "all" ? " primary" : ""}`}
              onClick={() => setActiveLayer("all")}
            >
              All 4 Layers ({master.total_parameters})
            </button>
            {(["core", "behavior", "overlay", "context"] as MasterPersonaLayer[]).map((lk) => (
              <button
                key={lk}
                type="button"
                className={`button small${activeLayer === lk ? " primary" : ""}`}
                onClick={() => setActiveLayer(lk)}
              >
                {lk.toUpperCase()} ({master.layer_counts[lk]})
              </button>
            ))}
          </div>
        </div>
      </section>

      <div className="grid-2">
        <section className="stack">
          {visibleLayers.map((lk) => {
            const items = master.layers[lk] ?? [];
            const groups = Array.from(new Set(items.map((a) => a.group)));
            return (
              <section key={lk} className="card">
                <h3 style={{ marginTop: 0 }}>{master.layer_titles[lk]} ({items.length})</h3>
                {groups.map((grp) => {
                  const gItems = items.filter((a) => a.group === grp);
                  return (
                    <div key={grp} className="table-wrap" style={{ marginBottom: 14 }}>
                      <table className="attr-table">
                        <caption>{grp} ({gItems.length})</caption>
                        <thead>
                          <tr>
                            <th>Parameter</th>
                            <th>Value</th>
                            <th>Status</th>
                            <th>Evidence</th>
                            <th>Source / Geo</th>
                          </tr>
                        </thead>
                        <tbody>
                          {gItems.map((a) => (
                            <tr key={a.field}>
                              <th title={a.field}>{a.label}</th>
                              <td>{a.display}</td>
                              <td title={a.reason ?? undefined}>{MASTER_STATUS_TEXT[a.status]}</td>
                              <td><EvidenceBadge evidence={{ evidence: a.evidence.evidence }} /></td>
                              <td className="small muted">
                                {a.evidence.dataset ?? "–"}
                                {a.evidence.source_year ? ` (${a.evidence.source_year})` : ""}
                                {a.evidence.geo_level === "district" ? " · district" : ""}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  );
                })}
              </section>
            );
          })}
        </section>

        <section className="stack">
          <section className="card" aria-labelledby="hba-h">
            <h2 id="hba-h">Household Budget Allocation (TÜİK HBA Shares)</h2>
            <p className="small muted" style={{ marginTop: 0 }}>
              Engel-curve &amp; tenure/climate-conditioned expenditure shares summing to 100.0%.
            </p>
            <div className="stack" style={{ gap: 8 }}>
              {EXPENDITURE_LABELS.map(([key, label]) => {
                const share = master.expenditure_shares[key] ?? 0;
                const pct = (share * 100).toFixed(1);
                return (
                  <div key={key}>
                    <div className="row" style={{ justifyContent: "space-between", fontSize: "0.88rem" }}>
                      <span>{label}</span>
                      <strong>{pct}%</strong>
                    </div>
                    <div style={{ height: 8, borderRadius: 4, background: "var(--surface-2, rgba(128,128,128,0.18))", overflow: "hidden", marginTop: 3 }}>
                      <div style={{ width: `${Math.min(100, share * 100)}%`, height: "100%", background: "var(--accent, #2563eb)" }} />
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="card" aria-labelledby="dom-card-h">
            <h2 id="dom-card-h">Domain-Sliced Agent Prompt Card</h2>
            <p className="small muted" style={{ marginTop: 0 }}>
              Select a policy domain to inspect the focused subset of parameters sent to an LLM agent (avoiding 1,290-dimension prompt dilution).
            </p>
            <div className="field" style={{ marginBottom: 10 }}>
              <label htmlFor="domain-card-select">Scenario domain preset</label>
              <select
                id="domain-card-select"
                value={selectedDomain}
                onChange={(e) => setSelectedDomain(e.target.value)}
              >
                {Object.entries(master.domain_labels).map(([dom, label]) => (
                  <option key={dom} value={dom}>{label}</option>
                ))}
              </select>
            </div>
            <pre className="prompt" style={{ maxHeight: 460, overflow: "auto" }}>
              {master.domain_cards[selectedDomain] ?? ""}
            </pre>
          </section>
        </section>
      </div>
    </section>
  );
}

function Detail({ populationId, syntheticId }: { populationId: string; syntheticId: string }) {
  const pop = useLinkPop();
  const d = useApi(`v2:rec:${populationId}:${syntheticId}`, (signal) => v2<RecordDetail>(`/populations/${populationId}/records/${syntheticId}`, { signal }));
  if (d.error) return <ErrorState error={d.error} onRetry={d.reload} what="persona" />;
  if (!d.data) return <Loading what="persona" />;
  const { persona, record, master_persona, linked_household } = d.data;
  const byField = new Map(persona.attributes.map((a) => [a.field, a]));
  return (
    <div className="stack">
      <Notice tone="info" title="This is a fictional synthetic resident generated from aggregate statistics.">{persona.kind_label} No real person, record or address is represented.</Notice>
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        {persona.eligibility.adult ? <Badge tone="good" glyph="✓">Adult: eligible for adult tasks</Badge> : <Badge tone="warn" glyph="!">Under 18: excluded from adult tasks</Badge>}
        <Badge tone="neutral" glyph="#">{persona.persona_id}</Badge>
        {master_persona ? (
          <Badge tone="good" glyph="★">
            {master_persona.populated_parameters}/{master_persona.total_parameters} Master Parameters ({master_persona.schema_version})
          </Badge>
        ) : null}
        {linked_household ? (
          <Badge tone="neutral" glyph="⌂">
            Household {linked_household.household_id} ({linked_household.household_size} members)
          </Badge>
        ) : null}
        <span className="small muted">Weight {record.population_weight.toFixed(1)} residents represented</span>
      </div>

      {linked_household ? (
        <section className="card stack" aria-labelledby="lhh-h">
          <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
            <div>
              <h2 id="lhh-h" style={{ margin: 0 }}>Linked Multi-Member Household (<code>{linked_household.household_id}</code>)</h2>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                Type: <strong>{linked_household.household_type.replaceAll("_", " ")}</strong> ·{" "}
                Tenure: <strong>{linked_household.shared_dwelling_tenure.replaceAll("_", " ")}</strong> ·{" "}
                Heating: <strong>{linked_household.shared_heating_fuel.replaceAll("_", " ")}</strong> ·{" "}
                Car: <strong>{linked_household.shared_car_ownership ? "Shared car available" : "No car"}</strong> ·{" "}
                Pooled Income: <strong>{fmtInt(linked_household.pooled_monthly_income_try)} TRY/mo</strong>{" "}
                (OECD-equivalised: <strong>{fmtInt(linked_household.equivalised_monthly_income_try)} TRY/mo</strong>, scale {linked_household.oecd_equivalence_scale})
              </p>
            </div>
          </div>
          <div className="table-wrap">
            <table>
              <caption>Co-residing synthetic household members ({linked_household.household_size})</caption>
              <thead>
                <tr>
                  <th>Member ID</th>
                  <th>Role</th>
                  <th>Age band</th>
                  <th>Sex</th>
                  <th>Marital</th>
                  <th>Labour / Student</th>
                </tr>
              </thead>
              <tbody>
                {linked_household.members.map((m) => (
                  <tr key={m.synthetic_id} style={m.synthetic_id === persona.synthetic_id ? { fontWeight: 600 } : undefined}>
                    <th>
                      {m.synthetic_id === persona.synthetic_id ? (
                        <span><code>{m.synthetic_id}</code> (this persona)</span>
                      ) : (
                        <Link href={withPop(`/personas/${m.synthetic_id}`, pop)}><code>{m.synthetic_id}</code></Link>
                      )}
                    </th>
                    <td>{m.household_role.replaceAll("_", " ")}</td>
                    <td>{m.age_group}</td>
                    <td>{m.sex}</td>
                    <td>{m.marital_status.replaceAll("_", " ")}</td>
                    <td>{m.student_status !== "not_student" ? m.student_status.replaceAll("_", " ") : m.labour_status.replaceAll("_", " ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      {master_persona ? <MasterLayersSection master={master_persona} /> : null}

      <details className="card">
        <summary style={{ cursor: "pointer", fontWeight: 600 }}>
          Core Population Record &amp; MatrAIx Crosswalk Baseline (11 core attributes · {persona.template_version})
        </summary>
        <div className="grid-2" style={{ marginTop: 14 }}>
          <section aria-labelledby="attrs-h">
            <h3 id="attrs-h">Core synthetic record attributes</h3>
            {CORE_GROUPS.map(([title, fields]) => (
              <div key={title} className="table-wrap" style={{ marginBottom: 12 }}>
                <table className="attr-table"><caption>{title}</caption><thead><tr><th>Attribute</th><th>Value</th><th>Model</th><th>Evidence</th><th>Source year</th></tr></thead>
                  <tbody>{fields.map((f) => byField.get(f)).filter(Boolean).map((a) => (
                    <tr key={a!.field}><th>{a!.label}</th><td>{a!.display}</td>
                      <td className={`status-${a!.status}`} title={a!.reason ?? undefined}>{STATUS_TEXT[a!.status]}</td>
                      <td><EvidenceBadge evidence={a!.evidence} /></td><td>{a!.evidence.source_year ?? "–"}</td></tr>))}</tbody></table>
              </div>
            ))}
          </section>
          <section className="stack">
            <section aria-labelledby="mv-h">
              <h3 id="mv-h">Baseline model-visible attributes</h3>
              <dl className="kv">{Object.entries(persona.model_visible).map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{byField.get(k)?.label ?? k}</dt><dd>{v}</dd></div>)}</dl>
              <details style={{ marginTop: 12 }}><summary>Baseline persona card ({persona.template_version})</summary>
                <div className="details-body"><pre className="prompt">{persona.persona_card}</pre><span className="small muted">sha256 {persona.persona_card_sha256.slice(0, 16)}…</span></div></details>
            </section>
            <section aria-labelledby="hid-h">
              <h3 id="hid-h">Hidden from baseline card</h3>
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{persona.hidden.map((h) => <li key={h.field}><code>{h.field}</code>: {h.reason}</li>)}</ul>
            </section>
            <section aria-labelledby="lim-h">
              <h3 id="lim-h">Evidence limitations</h3>
              {persona.limitations.length ? <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{persona.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
                : <p className="small muted">None recorded for the model-visible fields.</p>}
            </section>
            <section aria-labelledby="prov-h">
              <h3 id="prov-h">Source provenance</h3>
              <dl className="kv">
                <dt>Synthetic ID</dt><dd><code>{persona.synthetic_id}</code></dd>
                <dt>Population</dt><dd><code>{persona.population_id}</code> · seed {persona.provenance.generation_seed} · {persona.provenance.generator_version}</dd>
                <dt>Reference year</dt><dd>{persona.provenance.reference_year}</dd>
                <dt>Source years</dt><dd>{Object.entries(persona.provenance.source_years).map(([f, y]) => `${f}: ${y}`).join(" · ") || "–"}</dd>
                <dt>Sources</dt><dd>{persona.provenance.source_ids.map((s) => <code key={s} style={{ marginRight: 6 }}>{s}</code>)} <Link href={withPop("/data-sources", pop)}>details</Link></dd>
                <dt>Template</dt><dd>{persona.template_version}</dd>
                <dt>Represents</dt><dd>{fmtInt(persona.population_weight)} residents (sampling weight)</dd>
              </dl>
            </section>
          </section>
        </div>
      </details>
    </div>
  );
}

export default function PersonaDetailPage() {
  const { id } = useParams<{ id: string }>();
  const syntheticId = decodeURIComponent(id);
  return (
    <>
      <PageHeader title={`Persona ${syntheticId}`}>84-parameter, 4-layer grounded profile with source provenance, HBA budget shares, and domain-sliced agent prompt cards.</PageHeader>
      <PopulationGate what="persona details">{(pid) => <Detail populationId={pid} syntheticId={syntheticId} />}</PopulationGate>
    </>
  );
}
