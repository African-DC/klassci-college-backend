"""Politique de validation des versements institutionnels."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, StrictBool, model_validator


class FundingSurplusPolicy(StrEnum):
    """Que devient un montant reçu au-delà de la dette (voir `.claude/rules/trop-percu.md`).

    Les trois valeurs se lisent ; seule `REFUSER` s'enregistre pour l'instant.
    """

    REFUSER = "refuser"
    REMBOURSER_FINANCEUR = "rembourser_financeur"
    GARDER_ELEVE = "garder_eleve"


class FundingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    funding_enabled: StrictBool
    funding_validation_required: StrictBool
    funding_allow_self_validation: StrictBool
    #: Absent du corps : la mise à jour garde la valeur en base (voir le service).
    funding_surplus_policy: FundingSurplusPolicy = FundingSurplusPolicy.REFUSER

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if not self.funding_validation_required and self.funding_allow_self_validation:
            raise ValueError("La dérogation nécessite un circuit de validation.")
        return self
