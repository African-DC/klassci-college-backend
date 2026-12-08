"""Le courriel qui garde la mémoire d'une suppression.

Un journal d'audit vit dans la base : celui qui peut effacer une fiche peut,
en principe, atteindre la trace de son geste. Un courriel, lui, est déjà
parti. Il dort dans la boîte de réception du chef d'établissement, hors du
logiciel, et personne ne l'y rattrape.

D'où ce service. À chaque mise à la corbeille et à chaque suppression
définitive, il compose et envoie un message qui dit **qui**, **quand**,
**quoi exactement**, **pourquoi**, et **ce qui est parti avec**.

Deux principes de construction :

- **Le message est lu par un chef d'établissement**, pas par un
  développeur : français, accents, aucun identifiant technique mis en avant,
  aucune abréviation interne.
- **L'envoi ne bloque jamais la suppression.** Une boîte pleine, un serveur
  SMTP en panne ou une clé MailPulse périmée ne doivent pas empêcher une
  secrétaire de corriger une fiche créée en double. En cas d'échec, on
  journalise et on continue : c'est le seul arbitrage possible entre
  « la trace part » et « le logiciel reste utilisable ».
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.academic import SchoolSettings
from app.models.user import User
from app.services import email_service
from app.services.archive_service import ArchiveOutcome

logger = logging.getLogger(__name__)

#: Libellés lisibles des types d'entité. Le journal parle en « student » ;
#: une directrice, non.
_ENTITY_LABELS = {
    "student": "Fiche élève",
    "parent": "Fiche parent",
    "teacher": "Fiche enseignant",
    "staff": "Fiche personnel",
    "enrollment": "Inscription",
}


def parse_recipients(raw: str | None) -> list[str]:
    """Découpe la liste saisie dans les paramètres de l'école.

    Séparateurs tolérés : virgule, point-virgule, retour à la ligne. Une
    école qui colle trois adresses depuis un tableur ne doit pas voir son
    courriel partir dans le vide parce qu'elle a utilisé le mauvais signe.

    Les entrées sans arobase sont écartées : ce n'est pas une validation
    d'adresse complète, seulement de quoi éviter qu'un nom saisi par erreur
    fasse échouer tout l'envoi.
    """
    if not raw:
        return []
    tokens = raw.replace(";", ",").replace("\n", ",").split(",")
    recipients: list[str] = []
    for token in tokens:
        address = token.strip()
        if "@" not in address:
            continue
        if address not in recipients:
            recipients.append(address)
    return recipients


def resolve_recipients(school: SchoolSettings) -> list[str]:
    """À qui part le courriel.

    D'abord la liste configurée par l'école. À défaut, l'adresse de
    l'établissement, qui est celle du chef d'établissement dans la quasi
    totalité des collèges — c'est un repli, pas un idéal : la liste dédiée
    reste ce qu'on demande de renseigner.
    """
    recipients = parse_recipients(school.deletion_notice_emails)
    if recipients:
        return recipients
    return parse_recipients(school.email)


def _entity_label(entity_type: str) -> str:
    return _ENTITY_LABELS.get(entity_type, "Fiche")


def _format_datetime(moment: datetime) -> str:
    """Date lisible à la française. Pas d'ISO : ce mail n'est pas un log."""
    return moment.strftime("%d/%m/%Y à %H:%M")


def compose_notice(
    outcome: ArchiveOutcome,
    *,
    school: SchoolSettings,
    actor_name: str,
    occurred_at: datetime,
) -> tuple[str, str, str]:
    """Compose (objet, corps texte, corps HTML).

    Séparé de l'envoi pour être relisible et testable sans réseau : le
    contenu de ce message est ce qui fera foi devant un fondateur d'école,
    il mérite d'être vérifié ligne à ligne.
    """
    school_name = school.school_name or "l'établissement"
    geste = "Suppression définitive" if outcome.permanent else "Mise à la corbeille"
    subject = f"{geste} — {outcome.label} — {school_name}"

    if outcome.permanent:
        consequence = (
            "Cette fiche et les données qui en dépendaient ont été détruites. "
            "Elle ne peut plus être restaurée."
        )
        # « Fiche supprimée » et « fiche supprimée, accès révoqué » ne disent
        # pas la même chose au lendemain d'un licenciement. Le message dit
        # laquelle des deux a eu lieu, en toutes lettres.
        acces = outcome.access.sentence()
    else:
        consequence = (
            "Cette fiche a quitté les écrans mais rien n'a été détruit. "
            "Elle peut être restaurée depuis la corbeille."
        )
        acces = (
            "L'accès au logiciel n'est pas touché : le compte de connexion, "
            "s'il en existe un, continue de fonctionner. C'est ce qui permet "
            "de revenir en arrière sans avoir mis quelqu'un dehors entre-temps."
        )

    lignes = [
        f"{geste} dans KLASSCI — {school_name}",
        "",
        f"Élément : {_entity_label(outcome.entity_type)} — {outcome.label}",
        f"Auteur : {actor_name}",
        f"Date : {_format_datetime(occurred_at)}",
        f"Motif indiqué : {outcome.reason}",
        "",
        consequence,
        "",
        acces,
    ]

    if outcome.carried_away:
        lignes.append("")
        lignes.append("Emporté avec la fiche :")
        lignes.extend(f"  - {phrase}" for phrase in outcome.carried_away)
        lignes.append("")
        lignes.append(
            "Les versements encaissés, eux, sont conservés : ils portent "
            "désormais le nom et le matricule figés de l'élève, pour que les "
            "totaux de caisse déjà imprimés restent justes."
        )

    lignes.append("")
    lignes.append(
        "Ce message est envoyé automatiquement à chaque suppression. "
        "Conservez-le : il est la trace de l'acte hors du logiciel."
    )
    text_body = "\n".join(lignes)

    html_lignes = "".join(f"<li>{phrase}</li>" for phrase in outcome.carried_away)
    emporte_html = (
        f"<p><strong>Emporté avec la fiche :</strong></p><ul>{html_lignes}</ul>"
        "<p>Les versements encaissés, eux, sont conservés : ils portent désormais "
        "le nom et le matricule figés de l'élève, pour que les totaux de caisse "
        "déjà imprimés restent justes.</p>"
        if outcome.carried_away
        else ""
    )
    html_body = (
        f"<h2>{geste}</h2>"
        f"<p>{school_name}</p>"
        "<table cellpadding='6'>"
        f"<tr><td><strong>Élément</strong></td><td>{_entity_label(outcome.entity_type)} — "
        f"{outcome.label}</td></tr>"
        f"<tr><td><strong>Auteur</strong></td><td>{actor_name}</td></tr>"
        f"<tr><td><strong>Date</strong></td><td>{_format_datetime(occurred_at)}</td></tr>"
        f"<tr><td><strong>Motif indiqué</strong></td><td>{outcome.reason}</td></tr>"
        "</table>"
        f"<p>{consequence}</p>"
        f"<p><strong>{acces}</strong></p>"
        f"{emporte_html}"
        "<p><em>Ce message est envoyé automatiquement à chaque suppression. "
        "Conservez-le : il est la trace de l'acte hors du logiciel.</em></p>"
    )

    return subject, text_body, html_body


#: Le système agit seul : la suppression automatique. Le courriel doit le
#: dire, pour qu'on ne cherche pas un humain qui n'a rien fait.
SYSTEM_ACTOR_LABEL = "Le système (suppression automatique)"


async def _resolve_actor_name(db: AsyncSession, actor_id: int | None) -> str:
    """Nom lisible de l'auteur, ou son identifiant en dernier recours.

    On ne renonce jamais à nommer quelqu'un : « Utilisateur 12 » reste
    exploitable pour retrouver qui a agi, « inconnu » ne l'est pas.
    """
    if actor_id is None:
        return SYSTEM_ACTOR_LABEL
    if not actor_id:
        return "Utilisateur inconnu"
    # Les deux profils sont chargés dans la requête, pas au moment de lire le
    # nom : sous un moteur asynchrone, un chargement différé lève et le
    # courriel de trace ne part jamais. L'appelant avale l'exception, si bien
    # que la suppression réussit et que personne n'est averti — la panne la
    # plus silencieuse possible sur une fonctionnalité de traçabilité.
    statement = (
        select(User)
        .where(User.id == actor_id)
        .options(selectinload(User.staff_profile), selectinload(User.teacher_profile))
    )
    user = (await db.execute(statement)).scalar_one_or_none()
    if user is None:
        return f"Utilisateur {actor_id}"

    for profile_attr in ("staff_profile", "teacher_profile"):
        profile = getattr(user, profile_attr, None)
        if profile is not None:
            nom = f"{profile.first_name} {profile.last_name}".strip()
            if nom:
                return f"{nom} ({user.email})"
    return user.email


async def send_deletion_notice(db: AsyncSession, outcome: ArchiveOutcome) -> bool:
    """Envoie le courriel de trace. Retourne `True` si au moins un envoi a abouti.

    Ne lève jamais : l'appelant est au milieu d'une suppression et ne doit pas
    voir son opération échouer parce qu'un serveur de messagerie est
    injoignable.
    """
    from app.services import admin_service

    school = await admin_service.get_school_settings(db)
    recipients = resolve_recipients(school)
    if not recipients:
        # Rien n'est configuré : on le dit fort dans les journaux plutôt que
        # de bloquer la suppression. Une école qui découvre qu'elle n'a pas
        # de destinataire préfère l'apprendre par un avertissement que par
        # une secrétaire empêchée de corriger une fiche.
        logger.warning(
            "Aucun destinataire pour le courriel de suppression "
            "(school_settings.deletion_notice_emails et .email sont vides) — "
            "%s %s non notifie",
            outcome.entity_type,
            outcome.entity_id,
        )
        return False

    occurred_at = outcome.occurred_at or datetime.now()
    actor_name = await _resolve_actor_name(db, outcome.actor_id)
    subject, text_body, html_body = compose_notice(
        outcome, school=school, actor_name=actor_name, occurred_at=occurred_at
    )

    return await _deliver(school, recipients, subject, text_body, html_body)


async def _deliver(
    school: SchoolSettings,
    recipients: Sequence[str],
    subject: str,
    text_body: str,
    html_body: str,
) -> bool:
    """Achemine le message par le transport déjà en place.

    MailPulse d'abord quand l'école l'a configuré : c'est son propre
    expéditeur, celui que ses destinataires reconnaissent. Sinon le SMTP de
    la plateforme, qui porte déjà les courriels administratifs.

    Le garde `mailpulse_real_workflows_enabled` n'est volontairement PAS
    consulté ici : il protège les messages envoyés aux parents. Une trace de
    suppression ne doit pas dépendre d'un interrupteur destiné aux familles.
    """
    from app.services.mailpulse.settings_service import build_client

    delivered = False

    client = build_client(school) if school.mailpulse_enabled else None
    if client is not None:
        for recipient in recipients:
            result = await client.send_message(
                channel="email",
                recipient=recipient,
                subject=subject,
                body=text_body,
                sender_email=school.mailpulse_sender_email,
                sender_name=school.mailpulse_sender_name,
            )
            delivered = delivered or result.ok
        if delivered:
            return True
        logger.warning("MailPulse n'a pas pu remettre le courriel de suppression — repli SMTP")

    for recipient in recipients:
        delivered = email_service.send_email(recipient, subject, html_body, text_body) or delivered

    if not delivered:
        logger.warning(
            "Le courriel de suppression n'a pu etre remis a aucun destinataire (%s)",
            ", ".join(recipients),
        )
    return delivered


# ---------------------------------------------------------------------------
# Avertissement avant suppression automatique
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PendingPurge:
    """Un élève qui sera supprimé automatiquement, et à partir de quand."""

    label: str
    purge_on: datetime


def compose_purge_warning(
    items: Sequence[PendingPurge], *, school: SchoolSettings, days: int, warning_days: int
) -> tuple[str, str, str]:
    """Compose (objet, corps texte, corps HTML) de l'avertissement.

    Le message donne le délai, la liste, et le moyen d'éviter la suppression :
    restaurer la fiche, ou allonger le délai. Rien n'est supprimé avant que la
    direction ait pu réagir.
    """
    school_name = school.school_name or "l'établissement"
    nombre = len(items)
    subject = (
        f"Suppression automatique prévue — {nombre} "
        f"{'élève' if nombre == 1 else 'élèves'} — {school_name}"
    )
    lignes = [
        f"Suppression automatique prévue dans KLASSCI — {school_name}",
        "",
        (
            f"Les élèves ci-dessous sont dans la corbeille depuis plus de {days} jours "
            "et n'ont aucune trace dans le logiciel : ni versement, ni note, ni bulletin, "
            "ni présence, ni document. Ils seront supprimés définitivement à la date "
            "indiquée, sauf si vous intervenez."
        ),
        "",
    ]
    lignes.extend(f"  - {item.label} : à partir du {_format_day(item.purge_on)}" for item in items)
    lignes.extend(
        [
            "",
            "Pour conserver une fiche, restaurez-la depuis la corbeille. "
            f"Pour allonger le délai, modifiez-le dans les paramètres de l'établissement. "
            f"Cet avertissement est envoyé {warning_days} jours au moins avant la suppression.",
        ]
    )
    text_body = "\n".join(lignes)

    items_html = "".join(
        f"<li>{item.label} : à partir du {_format_day(item.purge_on)}</li>" for item in items
    )
    html_body = (
        "<h2>Suppression automatique prévue</h2>"
        f"<p>{school_name}</p>"
        f"<p>Les élèves ci-dessous sont dans la corbeille depuis plus de {days} jours "
        "et n'ont aucune trace dans le logiciel. Ils seront supprimés définitivement "
        "à la date indiquée, sauf si vous intervenez.</p>"
        f"<ul>{items_html}</ul>"
        "<p>Pour conserver une fiche, restaurez-la depuis la corbeille. Pour allonger "
        "le délai, modifiez-le dans les paramètres de l'établissement.</p>"
    )
    return subject, text_body, html_body


def _format_day(moment: datetime) -> str:
    return moment.strftime("%d/%m/%Y")


async def send_purge_warning(
    db: AsyncSession, items: Sequence[PendingPurge], *, days: int, warning_days: int
) -> bool:
    """Envoie l'avertissement groupé. Retourne `True` seulement si un envoi a abouti.

    L'appelant n'enregistre la trace de l'avertissement que sur un `True` : un
    avertissement qui n'est jamais parti ne doit pas compter comme donné, sans
    quoi l'élève serait supprimé sans que personne ait été prévenu.
    Ne lève jamais.
    """
    from app.services import admin_service

    if not items:
        return False
    try:
        school = await admin_service.get_school_settings(db)
        recipients = resolve_recipients(school)
        if not recipients:
            logger.warning(
                "Aucun destinataire pour l'avertissement de suppression automatique : "
                "%s élève(s) non avertis, aucune suppression ne partira pour eux",
                len(items),
            )
            return False
        subject, text_body, html_body = compose_purge_warning(
            items, school=school, days=days, warning_days=warning_days
        )
        return await _deliver(school, recipients, subject, text_body, html_body)
    except Exception:
        logger.exception("L'avertissement de suppression automatique n'a pas pu partir")
        return False
