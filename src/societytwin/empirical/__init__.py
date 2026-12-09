"""Verified loaders, KVKK Art. 6 guardrails, and schema normalizers for empirical datasets."""

from __future__ import annotations

from societytwin.empirical.audit import run_empirical_bundle_audit
from societytwin.empirical.eurostudent_uci import (
    load_eurostudent_topic,
    load_uci_gazi_evaluations,
    summarize_eurostudent_student_priors,
)
from societytwin.empirical.kvkk import (
    EBRD_KVKK_DENYLIST,
    WVS_KVKK_ART6_DENYLIST,
    assert_kvkk_safe_headers,
    verify_handover_checksums,
)
from societytwin.empirical.microdata import (
    from_ebrd_lits4_tr_row,
    from_wvs_tr_row,
    load_ebrd_lits4_tr_personas,
    load_wvs_tr_personas,
)
from societytwin.empirical.tuik_xls import (
    parse_tuik_he_field_table,
    parse_tuik_he_program_table,
    parse_tuik_youth_genai_2025,
    parse_tuik_youth_migration_reasons,
    parse_tuik_youth_provincial_2025,
    parse_tuik_youth_satisfaction_series,
)

__all__ = [
    "EBRD_KVKK_DENYLIST",
    "WVS_KVKK_ART6_DENYLIST",
    "assert_kvkk_safe_headers",
    "from_ebrd_lits4_tr_row",
    "from_wvs_tr_row",
    "load_ebrd_lits4_tr_personas",
    "load_eurostudent_topic",
    "load_uci_gazi_evaluations",
    "load_wvs_tr_personas",
    "parse_tuik_he_field_table",
    "parse_tuik_he_program_table",
    "parse_tuik_youth_genai_2025",
    "parse_tuik_youth_migration_reasons",
    "parse_tuik_youth_provincial_2025",
    "parse_tuik_youth_satisfaction_series",
    "run_empirical_bundle_audit",
    "summarize_eurostudent_student_priors",
    "verify_handover_checksums",
]
