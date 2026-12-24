"""Independent, frozen acceptance checks for a coding run."""

from ._internal import (
    AcceptanceError,
    freeze_contract,
    revise_contract,
    run_acceptance,
    verify_contract,
)

__all__ = [
    "AcceptanceError",
    "freeze_contract",
    "revise_contract",
    "run_acceptance",
    "verify_contract",
]
