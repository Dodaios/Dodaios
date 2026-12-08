"""The provider catalogue, under its old path for the UI.

The catalogue, the billing rule and every table now live in
``dodaios.providers.catalog``, which imports nothing from ``dodaios.ui`` so that code
below the UI layer can read them. This module holds no state: it re-exports the public
names, and each one is the same object as in the catalogue module. Private names are
read from ``dodaios.providers.catalog``.
"""

from __future__ import annotations

from dodaios.providers.catalog import (
    DICTATION_FAMILY_BY_SPEC_ID,
    DICTATION_SPEC_ID_BY_FAMILY,
    PROVIDERS,
    AltCredential,
    AuthMode,
    Billing,
    ProviderSpec,
    Tier,
    all_secret_keys,
    dictation_family_id,
    dictation_spec_id,
    get_spec,
    provider_billing,
    secret_slot_consumers,
)

__all__ = [
    "DICTATION_FAMILY_BY_SPEC_ID",
    "DICTATION_SPEC_ID_BY_FAMILY",
    "PROVIDERS",
    "AltCredential",
    "AuthMode",
    "Billing",
    "ProviderSpec",
    "Tier",
    "all_secret_keys",
    "dictation_family_id",
    "dictation_spec_id",
    "get_spec",
    "provider_billing",
    "secret_slot_consumers",
]
