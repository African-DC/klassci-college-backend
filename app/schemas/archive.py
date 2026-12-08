"""Schémas de la corbeille."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ArchivedEntryResponse(BaseModel):
    """Une fiche mise de côté : laquelle, quand, par qui, et pourquoi.

    Le motif et le nom de l'auteur ne sont pas décoratifs : sans eux, l'écran
    dirait qu'une fiche a disparu sans dire qui s'en est chargé ni pourquoi,
    et la personne qui hésite devant le bouton « restaurer » n'aurait aucun
    élément pour trancher.
    """

    entity_type: str
    entity_id: int
    label: str
    archived_at: datetime
    archived_by: int | None
    # Résolu à la lecture depuis les fiches ; absent si le compte auteur n'a
    # plus de fiche à son nom.
    archived_by_name: str | None
    reason: str | None
    #: Date à laquelle la suppression automatique aura lieu. `None` quand la
    #: fiche n'est pas éligible (autre sorte que l'élève, trace, délai désactivé).
    auto_delete_at: datetime | None = None
    #: Pourquoi la fiche reste dans la corbeille malgré le délai, en français.
    kept_reason: str | None = None


class ArchiveListResponse(BaseModel):
    items: list[ArchivedEntryResponse]
    total: int
    page: int
    size: int


#: Délais proposés à l'école. `None` (jamais) se choisit à part, explicitement.
RETENTION_CHOICES = (30, 90, 180, 365)


class TrashRetentionResponse(BaseModel):
    """Le délai de suppression automatique de l'établissement."""

    trash_retention_days: int | None
    #: Point de départ du délai. Remis à zéro à chaque changement de réglage.
    trash_retention_since: datetime | None


class TrashRetentionUpdate(BaseModel):
    """Nouveau délai. Le champ est obligatoire : `null` veut dire « jamais »."""

    trash_retention_days: Literal[30, 90, 180, 365] | None
