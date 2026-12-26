"""Explicit resident sidecars and multi-layer master persona enrichment."""

from societytwin.enrichment.master_persona import (
    MASTER_PARAMETER_SPECS,
    MASTER_SCHEMA_VERSION,
    enrich_master_persona,
    master_persona_schema_catalog,
    render_master_persona_card,
    resolve_tuik_data_dir,
)

MODEL_VERSION = 'registry_conditional_categorical_v1'
SCHEMA_VERSION = 'resident-extension-schema-1'

__all__ = [
    "MASTER_PARAMETER_SPECS",
    "MASTER_SCHEMA_VERSION",
    "MODEL_VERSION",
    "SCHEMA_VERSION",
    "enrich_master_persona",
    "master_persona_schema_catalog",
    "render_master_persona_card",
    "resolve_tuik_data_dir",
]
