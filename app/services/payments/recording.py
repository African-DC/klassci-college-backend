"""Enregistrement d'un paiement caissier — flow cible + flow legacy.

Le flow cible `record_enrollment_payment` matérialise le métier ivoirien :
caissier saisit montant sur une inscription, allocation auto-prioritaire.
Le flow legacy `create_payment` est conservé pour rétrocompat (POST /payments
granulaire) — il log un warning et crée également 1 PaymentAllocation 1:1
pour rester cohérent avec la nouvelle source de vérité.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import AuditAction, audit_log
from app.core.audit_values import ref, subject_of
from app.core.dependencies import TokenData
from app.core.exceptions import BusinessValidationError, NotFoundError
from app.core.payment_methods import DRAWER_METHODS, INSTITUTIONAL_FUNDING
from app.models.enrollment import EnrollmentStatus, is_closed
from app.models.fee import (
    EnrollmentFee,
    PaymentStatus,
    cash_remaining,
)
from app.repositories import payment_repository as repo
from app.schemas.payment import EnrollmentPaymentCreate, PaymentCreate, PaymentResponse
from app.services import cash_session_service, enrollment_notifications
from app.services.payments import methods as payment_methods
from app.services.payments._allocation import (
    plannable_fees,
    recompute_fee_status,
    resolve_allocation,
)
from app.services.payments._notification import Differer, dispatch_payment_notification
from app.services.payments._replay import avec_reste, versement_deja_ecrit
from app.services.payments._response import payment_to_response
from app.services.payments._state import logger
from app.services.payments.allocation_invariant import verifier as verifier_invariant
from app.services.payments.institutional import load_context
from app.services.payments.remaining import remaining_cash


async def _guard_method_and_drawer(
    db: AsyncSession, actor: TokenData, method: str, *, when: datetime
) -> None:
    """Les deux conditions à remplir avant d'écrire quoi que ce soit.

    D'abord le droit d'encaisser par ce moyen (établissement puis rôle), ensuite
    le tiroir. Les deux hors transaction, pour que le refus remonte tel quel.

    **Le tiroir ne concerne que les espèces.** La journée de caisse existe parce
    qu'un billet se compte le soir et qu'un écart se constate ; un virement ou
    un versement Wave laisse une trace bancaire ou opérateur et n'a rien à
    compter. La règle était jusqu'ici seulement supposée : ce flux ouvrait une
    journée de caisse pour TOUT versement, y compris un virement encaissé par un
    comptable qui n'a même pas `cash-session:manage` et ne pourra donc jamais la
    clôturer — pendant que le flux legacy, lui, n'en ouvrait aucune et laissait
    passer des espèces sur une journée déjà clôturée.
    """
    await payment_methods.ensure_method_allowed(db, actor, method)
    if method in DRAWER_METHODS:
        await cash_session_service.ensure_open_session(db, actor.user_id, when)


def _journal_versement(
    enrollment_id: int,
    data: EnrollmentPaymentCreate,
    splits: list[tuple[EnrollmentFee, Decimal]],
    demandees: dict[int, Decimal],
) -> dict[str, Any]:
    """Ce que le journal d'audit retient du versement.

    Il dit ce qui a été écrit ET qui l'a décidé : `allocations` est la
    répartition réellement portée en base, `directed_allocations` ce que le
    caissier a nommé. Les confondre laisserait croire qu'une cascade calculée
    est un choix humain, ou l'inverse.
    """
    journal: dict[str, Any] = {
        "enrollment_id": enrollment_id,
        "amount": str(data.amount),
        "method": data.method,
        "reference": data.reference,
        "allocation_mode": "manual" if demandees else "cascade",
        "allocations": [
            {"enrollment_fee_id": fee.id, "amount": str(allocated)} for fee, allocated in splits
        ],
    }
    if demandees:
        journal["directed_allocations"] = [
            {"enrollment_fee_id": fee_id, "amount": str(montant)}
            for fee_id, montant in demandees.items()
        ]
    return journal


@dataclass(frozen=True, slots=True)
class _Ecrit:
    """Ce qu'il faut savoir du versement écrit pour prévenir ensuite."""

    payment_id: int


async def record_enrollment_payment(
    db: AsyncSession,
    enrollment_id: int,
    data: EnrollmentPaymentCreate,
    *,
    actor: TokenData,
    differer: Differer | None = None,
    tenant_id: str | None = None,
) -> PaymentResponse:
    """Enregistre un versement à la caisse, alloué par priorité ou à la main.

    Décisions métier validées 2026-05-17 :
    - Priorité ASC sur `FeeCategory.priority` (Inscription 10 → Tenue 60 → reste 100).
    - Surplus → reject avec message clair (P0). Credit balance différé V2.
    - Audit log unique avec breakdown allocation.

    `data.allocations` ouvre la répartition manuelle. Absente, la cascade
    s'applique inchangée. Présente, chaque montant va au frais nommé et le
    reliquat cascade sur le reste dû. C'est le geste du guichet : « 30 000 sur
    l'inscription, le reste où il doit aller ». Ce qui borne la cascade borne
    aussi la répartition manuelle : jamais plus que le reste dû d'un frais,
    jamais sur un frais exonéré ou déposé en nature, jamais sur le frais d'une
    autre inscription.

    `data.idempotency_key` rend un renvoi inoffensif : la même clé rend le
    versement déjà écrit. Deux envois simultanés sous la même clé se
    départagent sur la contrainte d'unicité, et le perdant rend le gagnant.

    `differer` fait partir le message aux parents après la réponse.
    """
    institutional = data.method == INSTITUTIONAL_FUNDING
    if institutional:
        await _guard_method_and_drawer(db, actor, data.method, when=datetime.now())
    rejoue = await versement_deja_ecrit(db, enrollment_id, data, actor_id=actor.user_id)
    if rejoue is not None:
        return rejoue
    if not institutional:
        await _guard_method_and_drawer(db, actor, data.method, when=datetime.now())

    try:
        ecrit = await _ecrire_versement(db, enrollment_id, data, actor)
    except IntegrityError:
        await db.rollback()
        rejoue = await versement_deja_ecrit(db, enrollment_id, data, actor_id=actor.user_id)
        if rejoue is None:
            raise
        return rejoue

    refreshed = await repo.get_payment_with_allocations(db, ecrit.payment_id)
    if refreshed is None:
        raise NotFoundError("Payment", ecrit.payment_id)
    reste = await remaining_cash(db, enrollment_id)
    if refreshed.status == PaymentStatus.PENDING.value:
        return avec_reste(payment_to_response(refreshed), reste)

    await dispatch_payment_notification(
        db, refreshed, kind="received", differer=differer, tenant_id=tenant_id
    )

    # Le versement est passe : l'inscription attend sa validation. On ne
    # previent que tant qu'elle ne l'est pas : une famille qui paie en
    # plusieurs fois declencherait sinon une alerte par versement, et c'est
    # ainsi qu'un compteur cesse d'etre lu.
    inscription = getattr(refreshed, "enrollment", None)
    if inscription is not None and inscription.status in (
        EnrollmentStatus.PROSPECT,
        EnrollmentStatus.EN_VALIDATION,
    ):
        eleve = getattr(inscription, "student", None)
        nom = " ".join(
            p for p in (getattr(eleve, "last_name", ""), getattr(eleve, "first_name", "")) if p
        ).strip()
        await enrollment_notifications.prevenir_du_versement(
            db,
            enrollment_id=inscription.id,
            student_name=nom or "Un élève",
            montant=data.amount,
            moyen=data.method,
            reste=reste,
            createur_id=inscription.created_by,
            acteur_id=actor.user_id,
        )
    return avec_reste(payment_to_response(refreshed), reste)


async def _ecrire_versement(
    db: AsyncSession,
    enrollment_id: int,
    data: EnrollmentPaymentCreate,
    actor: TokenData,
) -> _Ecrit:
    """Écrit le versement et ses imputations, en une transaction, puis commit."""
    received_by = actor.user_id
    async with db.begin_nested():
        funding = None
        if data.method == INSTITUTIONAL_FUNDING:
            funding = await load_context(db, enrollment_id, actor.user_id, data)
        enrollment = await repo.get_enrollment_for_update(db, enrollment_id)
        if enrollment is None:
            raise NotFoundError("Enrollment", enrollment_id)
        if funding is not None and is_closed(enrollment.status):
            raise BusinessValidationError("Cette inscription est clôturée.")

        # Tous les frais, pas seulement ceux qui restent dus : c'est ce qui
        # permet de distinguer un frais deja solde d'un frais qui n'appartient
        # pas a cette inscription, sans payer une requete de plus pour le dire.
        #
        # `lock=True` tient ces lignes jusqu'au commit. Sans lui, l'annulation
        # d'un versement anterieur, qui verrouille les frais mais pas
        # l'inscription (`lifecycle.py`), recalculerait le reste du de ces
        # memes lignes pendant qu'on les lit : les deux transactions
        # decideraient sur un etat perime et ecriraient chacune le sien.
        tous_les_frais = await repo.get_enrollment_fees_ordered_by_priority(
            db, enrollment_id, lock=True
        )

        # Une requete groupee pour toute l'inscription, pas une par frais :
        # encaisser sur une inscription a six frais coutait six allers-retours
        # sequentiels a la base, le tiroir ouvert et la famille au guichet.
        deja_verse = await repo.completed_amounts_for_locked_fees(
            db, [fee.id for fee in tous_les_frais]
        )
        fees_with_paid: list[tuple[EnrollmentFee, Decimal]] = [
            (fee, deja_verse.get(fee.id, Decimal("0"))) for fee in tous_les_frais
        ]

        # Le meme predicat que l'apercu, pas un filtre recopie : les deux
        # chemins doivent voir exactement la meme liste.
        plannable = plannable_fees(fees_with_paid)
        if not plannable:
            raise BusinessValidationError(
                "Aucun frais à régler sur cette inscription "
                "(tous payés/exonérés ou frais non configurés)"
            )
        total_remaining = sum(
            (cash_remaining(fee.status, fee.amount, paid) for fee, paid in plannable),
            Decimal("0"),
        )

        if data.amount > total_remaining:
            raise BusinessValidationError(
                f"Montant versé ({data.amount} XOF) supérieur à la dette restante "
                f"({total_remaining} XOF). Veuillez ajuster le montant ou créer une "
                f"inscription pour l'année suivante."
            )

        # La meme porte que l'apercu affiche pendant la frappe : l'ecran ne peut
        # donc pas promettre une imputation refusee ici. Sans montant nomme,
        # elle ne trouve rien a redire et la cascade s'applique seule.
        issue = resolve_allocation(
            data.amount,
            fees_with_paid,
            ((ligne.enrollment_fee_id, ligne.amount) for ligne in data.allocations),
        )
        if issue.problems:
            raise BusinessValidationError(issue.problems[0].message)
        demandees, splits = issue.directed, issue.splits

        # L'INVARIANT, AVANT LA PREMIÈRE ÉCRITURE : la somme des allocations
        # vaut exactement le versement. Il tient aujourd'hui par construction —
        # le trop-perçu est refusé plus haut et la cascade consomme tout — mais
        # « par construction » cesse d'être vrai au premier chemin qui laisse
        # un reliquat non imputé. Ce reliquat-là serait alors encaissé, compté
        # au journal de caisse, et absent de tous les points par catégorie, qui
        # ne lisent que les allocations.
        verifier_invariant(data.amount, [(fee.id, part) for fee, part in splits])

        # Tous les moyens complètent immédiatement : la caissière ne saisit un
        # versement qu'une fois l'argent reçu ou le transfert confirmé sur son
        # téléphone. Un état « en attente » pour le virement et le chèque
        # relèverait d'un rapprochement bancaire, qui n'existe pas encore.
        pending = funding is not None and funding.validation_required
        payment = await repo.create_payment(
            db,
            enrollment_id=enrollment_id,
            enrollment_fee_id=None,  # NEW flow — pas de cible granulaire
            amount=data.amount,
            method=data.method,
            status=PaymentStatus.PENDING.value if pending else PaymentStatus.COMPLETED.value,
            reference=data.reference,
            received_by=received_by,
            notes=data.notes,
            idempotency_key=data.idempotency_key,
        )
        if funding is not None:
            payment.funding_organization_id = funding.organization_id
            payment.funding_organization_name = funding.organization_name
            payment.funding_category_name = funding.category_name
            payment.funding_request_hash = funding.request_hash

        for fee, allocated in splits:
            await repo.create_allocation(
                db,
                payment_id=payment.id,
                enrollment_fee_id=fee.id,
                amount=allocated,
            )

        await db.flush()

        # Les statuts se recalculent une fois les allocations écrites, sur un
        # seul relevé groupé : un aller-retour, pas un par frais touché.
        if not pending:
            for fee, allocated in splits:
                recompute_fee_status(fee, deja_verse.get(fee.id, Decimal("0")) + allocated)

        await db.flush()

        journal = _journal_versement(enrollment_id, data, splits, demandees)
        if funding is not None:
            journal.update(
                funding_organization_id=funding.organization_id,
                funding_organization_name=funding.organization_name,
                funding_category_name=funding.category_name,
                status=payment.status,
                validation_required=funding.validation_required,
            )

        # Nom et fiches liees pris sur l'inscription deja verrouillee et son
        # eleve deja precharge (`get_enrollment_for_update`) : le journal dit
        # « 50 000 FCFA, Aminata Traore » sans un aller-retour de plus au
        # guichet, la ou la famille attend.
        eleve = enrollment.student
        nom_eleve = subject_of(eleve) if eleve is not None else None
        fiches = [
            r
            for r in (
                ref("student", eleve.id if eleve is not None else None, nom_eleve),
                ref("enrollment", enrollment_id, nom_eleve),
            )
            if r
        ]

        await audit_log(
            db,
            entity_type="payment",
            action=AuditAction.CREATE,
            user_id=received_by,
            entity_id=payment.id,
            new_values=journal,
            subject_label=" · ".join(
                p for p in (f"{data.amount:,.0f} FCFA".replace(",", " "), nom_eleve) if p
            ),
            related=fiches or None,
        )

    await db.commit()
    return _Ecrit(payment_id=payment.id)


async def create_payment(
    db: AsyncSession,
    data: PaymentCreate,
    *,
    actor: TokenData,
) -> PaymentResponse:
    """LEGACY — paiement ciblant un frais spécifique.

    Conservé pour rétrocompat (FE caissier non encore refondu). Crée
    aussi une PaymentAllocation 1:1 pour cohérence avec le nouveau modèle.
    Nouveau code → `record_enrollment_payment`.
    """
    logger.warning(
        "POST /payments (legacy) appelé pour enrollment_fee_id=%s. "
        "Préférer POST /enrollments/{id}/payments (auto-allocation).",
        data.enrollment_fee_id,
    )

    received_by = actor.user_id
    await _guard_method_and_drawer(db, actor, data.method, when=datetime.now())

    async with db.begin_nested():
        enrollment_fee = await repo.get_enrollment_fee_for_update(db, data.enrollment_fee_id)
        if enrollment_fee is None:
            raise NotFoundError("EnrollmentFee", data.enrollment_fee_id)

        deja_verse = await repo.completed_amounts_for_locked_fees(db, [enrollment_fee.id])
        total_paid = deja_verse.get(data.enrollment_fee_id, Decimal("0"))
        remaining = cash_remaining(enrollment_fee.status, enrollment_fee.amount, total_paid)
        if remaining <= 0:
            raise BusinessValidationError(
                f"Cannot add payment: enrollment fee status is '{enrollment_fee.status}'"
            )
        if data.amount > remaining:
            raise BusinessValidationError(
                f"Payment amount {data.amount} exceeds remaining balance {remaining}"
            )

        # Le même invariant, sur le chemin legacy : ici la ventilation est 1:1
        # et ne peut pas s'écarter, mais la poser aux DEUX endroits est tout
        # l'intérêt d'un filet. Un filet posé sur un seul chemin ne dit rien de
        # l'autre, et c'est toujours l'autre qui dérive.
        verifier_invariant(data.amount, [(data.enrollment_fee_id, data.amount)])

        payment = await repo.create_payment(
            db,
            enrollment_id=enrollment_fee.enrollment_id,
            enrollment_fee_id=data.enrollment_fee_id,
            amount=data.amount,
            method=data.method,
            status=PaymentStatus.COMPLETED.value,
            reference=data.reference,
            received_by=received_by,
            notes=data.notes,
        )

        await repo.create_allocation(
            db,
            payment_id=payment.id,
            enrollment_fee_id=data.enrollment_fee_id,
            amount=data.amount,
        )
        await db.flush()

        recompute_fee_status(enrollment_fee, total_paid + data.amount)
        await db.flush()

        await audit_log(
            db,
            entity_type="payment",
            action=AuditAction.CREATE,
            user_id=received_by,
            entity_id=payment.id,
            new_values={
                "enrollment_id": enrollment_fee.enrollment_id,
                "enrollment_fee_id": data.enrollment_fee_id,
                "amount": str(data.amount),
                "method": data.method,
                "reference": data.reference,
                "enrollment_fee_status": enrollment_fee.status,
                "legacy_path": True,
            },
        )

    await db.commit()

    refreshed = await repo.get_payment_with_allocations(db, payment.id)
    if refreshed is None:
        raise NotFoundError("Payment", payment.id)

    await dispatch_payment_notification(db, refreshed, kind="received")
    return payment_to_response(refreshed)
