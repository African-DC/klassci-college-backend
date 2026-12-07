"""Politique de validation des versements institutionnels."""

from typing import Self

from pydantic import BaseModel, ConfigDict, StrictBool, model_validator


class FundingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    funding_enabled: StrictBool
    funding_validation_required: StrictBool
    funding_allow_self_validation: StrictBool

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if not self.funding_validation_required and self.funding_allow_self_validation:
            raise ValueError("La dérogation nécessite un circuit de validation.")
        return self
