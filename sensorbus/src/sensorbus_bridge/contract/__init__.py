"""Contract: the YAML description of the bus protocol and sensor profiles."""

from .loader import ContractStatus, ContractStore
from .migrations import CONTRACT_SCHEMA_VERSION, UnsupportedVersionError
from .model import (
    Contract,
    FieldDef,
    Framing,
    HeaderField,
    Override,
    Profile,
    PublishSettings,
)
from .validation import ContractError, parse_contract

__all__ = [
    "CONTRACT_SCHEMA_VERSION",
    "Contract",
    "ContractError",
    "ContractStatus",
    "ContractStore",
    "FieldDef",
    "Framing",
    "HeaderField",
    "Override",
    "Profile",
    "PublishSettings",
    "UnsupportedVersionError",
    "parse_contract",
]
