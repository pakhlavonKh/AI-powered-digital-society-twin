"use client";

import { useState } from "react";
import { Badge } from "@/components/StatusBadge";
import { v2, type AnkaraDistrictItem, type AnkaraDistrictsAtlas } from "@/lib/api/v2";
import { fmtInt } from "@/lib/format";
import { useApi } from "@/lib/useApi";

type MetricKey = "ses_average_score" | "total_population" | "ses_upper_ab_pct" | "ses_lower_de_pct" | "synthetic_records";

const METRICS: { key: MetricKey; label: string; fmt: (d: AnkaraDistrictItem) => string }[] = [
  { key: "ses_average_score", label: "SES Score (97–178)", fmt: (d) => d.ses_average_score.toFixed(1) },
  { key: "total_population", label: "2025 Population", fmt: (d) => fmtInt(d.total_population) },
  { key: "ses_upper_ab_pct", label: "Upper Class (A/A+ & B %)", fmt: (d) => `${d.ses_upper_ab_pct.toFixed(1)}%` },
  { key: "ses_lower_de_pct", label: "Lower Class (D & E %)", fmt: (d) => `${d.ses_lower_de_pct.toFixed(1)}%` },
  { key: "synthetic_records", label: "Synthetic Records", fmt: (d) => fmtInt(d.synthetic_records) },
];

function colorForRatio(t: number, invert = false): string {
  const r = Math.max(0, Math.min(1, invert ? 1 - t : t));
  // Smooth blue -> teal -> amber/emerald choropleth ramp
  const hue = Math.round(215 - r * 70);
  const sat = Math.round(62 + r * 22);
  const light = Math.round(64 - r * 24);
  return `hsl(${hue}, ${sat}%, ${light}%)`;
}

export function AnkaraDistrictMap({
  populationId,
  selectedDistricts = [],
  onSelectDistrict,
}: {
  populationId: string;
  selectedDistricts?: string[];
  onSelectDistrict?: (districtName: string) => void;
}) {
  const [metric, setMetric] = useState<MetricKey>("ses_average_score");
  const [active, setActive] = useState<string>("Çankaya");
  const atlas = useApi(
    `v2:ankara-districts:${populationId}`,
    (signal) => v2<AnkaraDistrictsAtlas>("/geography/ankara-districts", { query: { population_id: populationId }, signal }),
  );

  if (!atlas.data) return null;
  const { districts, total_official_population } = atlas.data;
  const vals = districts.map((d) => Number(d[metric] ?? 0));
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const activeItem = districts.find((d) => d.district_name === active) ?? districts[0];
  const metricInfo = METRICS.find((m) => m.key === metric) ?? METRICS[0];

  return (
    <section className="card stack" aria-labelledby="ank-dist-h">
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <div>
          <h2 id="ank-dist-h" style={{ margin: 0 }}>Ankara 25-District Sub-Provincial Spatial Atlas</h2>
          <p className="small muted" style={{ margin: "3px 0 0" }}>
            Official ADNKS 2025 total: <strong>{fmtInt(total_official_population)}</strong> residents · SES range{" "}
            <strong>{atlas.data.ses_min.toFixed(1)}</strong> (Evren) – <strong>{atlas.data.ses_max.toFixed(1)}</strong> (Çankaya) · EGO Bus &amp; Rail corridors
          </p>
        </div>
        <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
          {METRICS.map((m) => (
            <button
              key={m.key}
              type="button"
              className={`button small${metric === m.key ? " primary" : ""}`}
              onClick={() => setMetric(m.key)}
            >
              {m.label}
            </button>
          ))}
        </div>
      </div>

      <div className="grid-2" style={{ alignItems: "start" }}>
        <div style={{ background: "var(--surface-2, rgba(128,128,128,0.08))", borderRadius: 8, padding: 8 }}>
          <svg
            viewBox="0 0 900 520"
            role="img"
            aria-label="Ankara 25-district spatial bubble map"
            style={{ width: "100%", height: "auto", display: "block" }}
          >
            <rect x="10" y="10" width="880" height="500" rx="10" fill="none" stroke="currentColor" strokeOpacity="0.12" />
            {districts.map((d) => {
              const v = Number(d[metric] ?? 0);
              const t = hi > lo ? (v - lo) / (hi - lo) : 0.5;
              const popScale = Math.sqrt(Math.max(4_000, d.total_population) / 960_000);
              const radius = Math.round(11 + popScale * 28);
              const isSelected = selectedDistricts.includes(d.district_name) || active === d.district_name;
              const fill = colorForRatio(t, metric === "ses_lower_de_pct");
              return (
                <g
                  key={d.district_name}
                  tabIndex={0}
                  role="button"
                  aria-label={`${d.district_name}: ${metricInfo.fmt(d)}`}
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => setActive(d.district_name)}
                  onFocus={() => setActive(d.district_name)}
                  onClick={() => {
                    setActive(d.district_name);
                    onSelectDistrict?.(d.district_name);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setActive(d.district_name);
                      onSelectDistrict?.(d.district_name);
                    }
                  }}
                >
                  <circle
                    cx={d.svg_x}
                    cy={d.svg_y}
                    r={radius}
                    fill={fill}
                    fillOpacity={isSelected ? 0.95 : 0.78}
                    stroke={isSelected ? "#111827" : "#ffffff"}
                    strokeWidth={isSelected ? 2.6 : 1.2}
                  />
                  {(d.total_population >= 150_000 || isSelected) ? (
                    <text
                      x={d.svg_x}
                      y={d.svg_y - radius - 5}
                      textAnchor="middle"
                      fontSize="11"
                      fontWeight={isSelected ? "700" : "500"}
                      fill="currentColor"
                    >
                      {d.district_name}
                    </text>
                  ) : null}
                </g>
              );
            })}
          </svg>
          <p className="small muted" style={{ margin: "6px 4px 0" }}>
            Circle area is proportional to 2025 ADNKS district population; color encodes <strong>{metricInfo.label}</strong>. Click any district to filter synthetic residents.
          </p>
        </div>

        {activeItem ? (
          <div className="card stack" style={{ margin: 0 }}>
            <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
              <h3 style={{ margin: 0 }}>{activeItem.district_name}</h3>
              <Badge tone={activeItem.zone === "metropolitan_core" ? "good" : "neutral"}>
                {activeItem.zone.replaceAll("_", " ")}
              </Badge>
            </div>
            <dl className="kv">
              <dt>Official 2025 Population</dt><dd>{fmtInt(activeItem.total_population)} ({activeItem.urban_share_pct}% urban centre)</dd>
              <dt>SES Average Score</dt><dd><strong>{activeItem.ses_average_score.toFixed(2)}</strong></dd>
              <dt>Household SES Classes</dt>
              <dd>
                Upper (A/A+/B): <strong>{activeItem.ses_upper_ab_pct}%</strong> · Middle (C1/C2): <strong>{activeItem.ses_middle_c_pct}%</strong> · Lower (D/E): <strong>{activeItem.ses_lower_de_pct}%</strong>
              </dd>
              <dt>Synthetic Records</dt><dd>{fmtInt(activeItem.synthetic_records)} records ({fmtInt(activeItem.represented_population)} weighted residents)</dd>
              <dt>EGO Bus &amp; Rail Corridors</dt>
              <dd>{activeItem.transit_corridors.join(" · ")}</dd>
            </dl>
            {onSelectDistrict ? (
              <div className="row">
                <button
                  type="button"
                  className="button small primary"
                  onClick={() => onSelectDistrict(activeItem.district_name)}
                >
                  {selectedDistricts.includes(activeItem.district_name)
                    ? `Clear ${activeItem.district_name} filter`
                    : `Filter population to ${activeItem.district_name}`}
                </button>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}
