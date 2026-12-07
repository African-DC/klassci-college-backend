"""Bilan des prises en charge par financeur : ce qui a été déposé, et dans quel état."""

from pydantic import BaseModel, ConfigDict


class FundingSummaryAmounts(BaseModel):
    """Les cinq montants d'un périmètre, et le nombre de versements qui le composent.

    Les quatre états (en attente, validé, rejeté, annulé) additionnés donnent
    exactement `total_recorded`. Un état qui ne rentre dans aucun des quatre
    fait échouer le bilan plutôt que de disparaître.
    """

    model_config = ConfigDict(extra="forbid")

    payment_count: int
    total_recorded: float
    total_pending: float
    total_validated: float
    total_rejected: float
    total_cancelled: float


class FundingSummaryOrganization(FundingSummaryAmounts):
    funding_organization_id: int
    name: str
    #: Le nom de la catégorie de frais filtrée. Absent sans filtre de catégorie.
    category_name: str | None = None


class FundingSummaryResponse(BaseModel):
    organizations: list[FundingSummaryOrganization]
    totals: FundingSummaryAmounts
