"""KVKK Article 6 compliance guards and SHA-256 integrity verification for empirical datasets."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from societytwin.training.corpus import KVKKComplianceError

# 48 KVKK Art. 6 special-category columns removed from WVS Wave 7 Türkiye (v5.1 -> kvkk_safe)
WVS_KVKK_ART6_DENYLIST: frozenset[str] = frozenset({
    "Q4", "Q6", "Q47", "Q64",
    "Q94", "Q95", "Q96", "Q97", "Q98", "Q99", "Q100", "Q101", "Q102", "Q103", "Q104", "Q105",
    "Q164", "Q165", "Q166", "Q167", "Q168", "Q169", "Q170", "Q171", "Q172", "Q173", "Q174", "Q175",
    "Q182", "Q199", "Q221", "Q222", "Q223", "Q223_ABREV", "Q223_LOCAL", "Q240",
    "Q289", "Q289CS9", "Q290",
    "SACSECVAL", "SACSECVALB", "I_DEVOUT", "I_RELIGIMP", "I_RELIGBEL", "I_RELIGPRAC",
    "DISBELIEF", "I_HOMOLIB", "I_ABORTLIB",
})

# Direct PII + KVKK Art. 6 sensitive fields excluded from EBRD LiTS IV Türkiye (in addition to all q811* fields)
EBRD_KVKK_DENYLIST: frozenset[str] = frozenset({
    "interviewerid", "telephone_land", "telephone_mobile", "hhaddress", "town", "postcode",
    "know_resp_name", "rand_resp_name",
    "q106a", "q106b", "q234", "q234_other", "q320a", "q325a", "q336a", "q341a",
    "q812", "q813", "language",
    "q403_2_skip", "q403l", "q408e", "q814_skip", "q814", "q814b", "q814c", "q836a", "q836b",
    "q401a_g_skip", "q401a", "q401g", "q403g", "q407b_skip", "q407b",
    "q408_1_skip", "q408_2_skip", "q408a", "q408b", "q408c", "q408d",
    "q414_1_skip", "q414_2_skip", "q414a", "q414b", "q414c", "q5133", "q835b",
    "q7035", "q7036", "q7071a", "q7071b", "q7071c", "q7071d",
    "q801", "q802", "q802a", "q803", "q804", "q805", "q806",
    "q8071", "q8072", "q8073_skip", "q80731", "q80732", "q80733", "q80734", "q80735", "q80736", "q80737",
    "q808a", "q808b", "q808c", "q808d", "q808e", "q808f",
    "q809a", "q809b", "q809c", "q809d",
    "q826_2_skip", "q826b", "q827aa_skip", "q827aa", "q827ab", "q827ac", "q827af",
    "q829_1_skip", "q829_2_skip", "q829a", "q829b", "q829c", "q829d",
    "q830_skip", "q830", "q831_skip", "q831e",
})

# Core manifest-stripped columns for strict unstripped-file detection vs additive hardening
_EBRD_HANDOVER_STRIPPED_EXPLICIT: frozenset[str] = EBRD_KVKK_DENYLIST - {"q106a", "q106b", "q234"}


def find_forbidden_kvkk_columns(
    headers: Sequence[str],
    *,
    dataset_kind: Literal["wvs_wave7_tr", "ebrd_lits4_tr", "generic"] = "generic",
    include_hardened_ebrd: bool = False,
) -> list[str]:
    """Return any column names violating KVKK Art. 6 or direct-PII exclusion rules."""
    hdrs = [h.strip() for h in headers if h is not None and h.strip() != ""]
    if dataset_kind == "wvs_wave7_tr":
        return sorted(h for h in hdrs if h in WVS_KVKK_ART6_DENYLIST)
    if dataset_kind == "ebrd_lits4_tr":
        explicit = EBRD_KVKK_DENYLIST if include_hardened_ebrd else _EBRD_HANDOVER_STRIPPED_EXPLICIT
        return sorted(h for h in hdrs if h in explicit or h.lower().startswith("q811"))
    generic_bad = {
        "tc_kimlik_no", "tckn", "phone_number", "telephone_mobile", "telephone_land",
        "email", "e_posta", "hhaddress", "ad_soyad", "political_opinion",
        "religious_belief", "ethnic_origin", "sect", "biometric_id", "genetic_id",
        "health_diagnosis",
    }
    return sorted(h for h in hdrs if h.lower() in generic_bad)


def assert_kvkk_safe_headers(
    headers: Sequence[str],
    *,
    dataset_kind: Literal["wvs_wave7_tr", "ebrd_lits4_tr", "generic"] = "generic",
    include_hardened_ebrd: bool = False,
) -> None:
    """Raise ``KVKKComplianceError`` if forbidden PII or Art. 6 columns appear in dataset headers."""
    bad = find_forbidden_kvkk_columns(
        headers,
        dataset_kind=dataset_kind,
        include_hardened_ebrd=include_hardened_ebrd,
    )
    if bad:
        raise KVKKComplianceError(
            f"Forbidden PII / KVKK Art. 6 columns present for dataset '{dataset_kind}' "
            f"({len(bad)} cols): {bad[:10]}"
        )


def verify_handover_checksums(handover_dir: str | Path) -> dict[str, Any]:
    """Verify all entries inside ``SHA256SUMS.txt`` under an empirical handover directory."""
    root = Path(handover_dir)
    sums_path = root / "SHA256SUMS.txt"
    if not sums_path.is_file():
        raise FileNotFoundError(f"Checksum manifest not found: {sums_path}")

    verified: list[str] = []
    missing: list[str] = []
    mismatched: list[dict[str, str]] = []
    for raw_line in sums_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        expected_hex, rel_raw = line.split(None, 1)
        rel = rel_raw.lstrip("*").strip()
        target = root / rel
        if not target.is_file():
            missing.append(rel)
            continue
        actual_hex = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hex.lower() != expected_hex.lower():
            mismatched.append({"file": rel, "expected": expected_hex, "actual": actual_hex})
        else:
            verified.append(rel)

    return {
        "handover_dir": str(root),
        "total_entries": len(verified) + len(missing) + len(mismatched),
        "verified_count": len(verified),
        "missing": missing,
        "mismatched": mismatched,
        "passed": len(missing) == 0 and len(mismatched) == 0 and len(verified) > 0,
    }
