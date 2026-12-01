"use client";

import Link from "next/link";
import { PageHeader } from "@/components/PageHeader";
import { CandidateV2Studio } from "@/components/university/CandidateV2Studio";

export default function CandidatesV2Page() {
  return (
    <div className="stack" style={{ gap: 18 }}>
      <PageHeader
        title="Candidate Population v2"
        actions={
          <Link className="button small" href="/university">
            University Sim &rarr;
          </Link>
        }
      >
        Staged synthetic candidate enrichment pipeline (<code>demographics_v2</code> &rarr; <code>academic_v2</code>{" "}
        &rarr; <code>economic_v2</code> &rarr; <code>intelligence_v2</code> &rarr; statistical Method A / LLM Method B
        &amp; compatibility handoff checks). Experimental development outputs, not calibrated ÖSYM applicant behavior.
      </PageHeader>
      <CandidateV2Studio />
    </div>
  );
}
