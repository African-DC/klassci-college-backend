"""Schémas Pydantic pour les paiements.

Architecture (refactor 2026-05-17) :
- `EnrollmentPaymentCreate` — body pour POST /enrollments/{id}/payments (cible).
- `PaymentCreate` — body legacy pour POST /payments (DEPRECATED, conservé pour rétrocompat).
- `PaymentResponse` — inclut maintenant `enrollment_id` + `allocations[]` + `status_label`.
- `PaymentAllocationPreview` — preview de l'allocation avant submit (UX caissier).
"""

from datetime import datetime
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.payment_methods import CONFIGURABLE_METHODS, INSTITUTIONAL_FUNDING, SELECTABLE_METHODS
from app.schemas.fee import FeeEntitlement

#: Ce qu'un formulaire peut soumettre. `mobile_money` en est volontairement
#: absent : la valeur reste lisible en base mais n'est plus saisissable depuis
#: que les quatre operateurs ivoiriens sont distingues.
_ALLOWED_METHODS = set(SELECTABLE_METHODS)


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


class PaymentAllocationItem(BaseModel):
    """Une imputation nommée par le caissier : ce montant, sur ce frais.

    Sert le cas du guichet : « je pose 30 000 sur l'inscription, et le reste va
    où il doit aller ». Les lignes nommées sont imputées telles quelles, le
    reliquat éventuel cascade ensuite par priorité comme d'habitude.
    """

    enrollment_fee_id: int = Field(gt=0)
    amount: Decimal

    @field_validator("amount")
    @classmethod
    def amount_positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("allocation amount must be positive")
        return v


class EnrollmentPaymentCreate(BaseModel):
    """Body du nouvel endpoint POST /enrollments/{id}/payments (Wave-style)."""

    amount: Decimal
    method: str
    reference: str | None = None
    notes: str | None = None
    funding_organization_id: int | None = Field(default=None, gt=0)
    #: Tirée par l'écran au moment de l'envoi, renvoyée identique à chaque
    #: nouvelle tentative. Une clé déjà vue rend le versement déjà enregistré.
    idempotency_key: str | None = Field(
        default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    #: Imputations nommées, facultatives. Absent ou vide : allocation en
    #: cascade par priorité, le comportement historique, inchangé. Renseigné :
    #: chaque montant va au frais désigné et le reliquat cascade sur le reste
    #: dû. Le plafond borne la taille du corps reçu, pas le métier : une
    #: inscription compte une dizaine de frais, pas cinquante.
    allocations: list[PaymentAllocationItem] = Field(default_factory=list, max_length=50)

    @field_validator("amount")
    @classmethod
    def amount_positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("amount must be positive")
        return v

    @field_validator("allocations", mode="before")
    @classmethod
    def null_vaut_vide(cls, v: object) -> object:
        """`"allocations": null` vaut « rien de nommé », pas un refus.

        Un formulaire qui ne coche aucune imputation envoie tantôt le champ
        absent, tantôt `null` : les deux disent la même chose et doivent
        cascader, plutôt que rendre une erreur de validation illisible.
        """
        return [] if v is None else v

    @field_validator("method")
    @classmethod
    def valid_method(cls, v: str) -> str:
        if v not in CONFIGURABLE_METHODS:
            raise ValueError(f"method must be one of {sorted(CONFIGURABLE_METHODS)}")
        return v

    @model_validator(mode="after")
    def validate_funding(self) -> Self:
        if self.method != INSTITUTIONAL_FUNDING:
            if self.funding_organization_id is not None:
                raise ValueError("Un financeur est réservé aux prises en charge.")
            return self
        if self.funding_organization_id is None:
            raise ValueError("Sélectionnez un organisme financeur.")
        if not self.idempotency_key:
            raise ValueError("Une clé d'idempotence est obligatoire.")
        if not self.reference or not self.reference.strip() or len(self.reference.strip()) > 100:
            raise ValueError("Une référence justificative de 1 à 100 caractères est obligatoire.")
        self.reference = self.reference.strip()
        if self.amount > Decimal("9999999999999.99") or self.amount % Decimal("0.01"):
            raise ValueError("Montant institutionnel invalide.")
        if any(line.amount % Decimal("0.01") for line in self.allocations):
            raise ValueError("Les imputations doivent avoir au plus deux décimales.")
        return self


class PaymentCreate(BaseModel):
    """DEPRECATED — body legacy de POST /payments (cible un frais granulaire).

    Conservé pour rétrocompat ; le router log un warning. Tout nouveau code
    doit utiliser `EnrollmentPaymentCreate` + `POST /enrollments/{id}/payments`.
    """

    enrollment_fee_id: int
    amount: Decimal
    method: str
    reference: str | None = None
    notes: str | None = None
    funding_organization_id: int | None = None

    @model_validator(mode="after")
    def refuse_funding(self) -> Self:
        if self.funding_organization_id is not None:
            raise ValueError("Utilisez le parcours de paiement par inscription.")
        return self

    @field_validator("amount")
    @classmethod
    def amount_positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("amount must be positive")
        return v

    @field_validator("method")
    @classmethod
    def valid_method(cls, v: str) -> str:
        if v not in _ALLOWED_METHODS:
            raise ValueError(f"method must be one of {sorted(_ALLOWED_METHODS)}")
        return v


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class PaymentAllocationResponse(BaseModel):
    """Un split d'un paiement vers un frais spécifique."""

    id: int
    enrollment_fee_id: int
    amount: Decimal
    fee_category_name: str | None = None
    #: Ce que ce frais ouvre a la famille. Repris de la categorie : sans lui,
    #: l'ecran affiche un montant sans jamais dire ce qu'il achete.
    fee_category_entitlements: list[FeeEntitlement] = Field(default_factory=list)
    fee_category_priority: int | None = None
    enrollment_fee_status_after: str | None = None

    model_config = ConfigDict(from_attributes=True)


class FundingDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(max_length=500)


class PaymentCancel(BaseModel):
    """Le motif d'une annulation, obligatoire.

    Une annulation d'encaissement est exactement l'écriture qu'un contrôle
    vient relire. Sans phrase qui la justifie, elle ne se défend pas — et un
    caissier qui pourrait annuler sans rien écrire pourrait encaisser puis
    effacer.

    La longueur minimale n'est **pas** ici : elle se mesure après avoir réduit
    les espaces, ce que Pydantic ne fait pas. Deux mesures sur deux chaînes
    différentes refuseraient « abc    def » d'un côté et l'accepteraient de
    l'autre. `MOTIF_MINIMUM` est la seule règle ; ce plafond ne borne que la
    taille du corps reçu.
    """

    reason: str = Field(max_length=2000)


class PaymentReallocate(BaseModel):
    """Deplacer une imputation d'un frais vers un autre, sur ce versement.

    Le montant est borne par deux plafonds que seul le serveur connait — ce
    qui est reellement impute sur le frais de depart, et le reste du frais
    d'arrivee. Les poser ici en dupliquerait la regle sans pouvoir la tenir :
    Pydantic ne lit pas la base. Le seul controle qui vaille ici est qu'on
    deplace quelque chose de positif.

    `reason` suit la meme regle que le motif d'annulation, et pour la meme
    raison : la longueur minimale se mesure apres reduction des espaces, ce
    que Pydantic ne fait pas. Voir `_correction.MOTIF_MINIMUM`.
    """

    from_enrollment_fee_id: int
    to_enrollment_fee_id: int
    amount: Decimal = Field(gt=0)
    reason: str = Field(max_length=2000)


class PaymentResponse(BaseModel):
    id: int
    #: `None` quand l'élève a été supprimé définitivement. Le versement, lui,
    #: reste : la caisse avait compté cet argent et les points journaliers
    #: déjà imprimés le disent. Le nom figé prend alors le relais.
    enrollment_id: int | None = None
    # DEPRECATED — conservé pour rétrocompat 1 release.
    enrollment_fee_id: int | None = None
    amount: Decimal
    method: str
    status: str
    reference: str | None
    received_by: int | None
    funding_organization_id: int | None = None
    funding_organization_name: str | None = None
    funding_category_name: str | None = None
    funding_validated_by: int | None = None
    funding_validated_at: datetime | None = None
    funding_validation_reason: str | None = None
    #: Qui a encaissé, en clair. Sans lui, la ligne ne répond pas à la
    #: première question qu'on lui pose au moment d'un contrôle de caisse.
    received_by_name: str | None = None
    notes: str | None
    created_at: datetime
    updated_at: datetime
    #: Renseignés seulement sur un versement annulé. Le motif figure sur le
    #: bordereau et sur le reçu réimprimé : c'est la trace que
    #: l'intangibilité exige, et elle doit se lire sans ouvrir l'audit.
    cancelled_at: datetime | None = None
    cancelled_by: int | None = None
    cancelled_by_name: str | None = None
    cancellation_reason: str | None = None
    # Enriched from joins
    student_name: str | None = None
    student_photo_url: str | None = None
    fee_name: str | None = None
    #: Identité figée, recopiée sur le versement avant la suppression de la
    #: fiche élève. Renseignée aussi dès la mise à la corbeille.
    student_matricule: str | None = None
    #: `True` quand la fiche élève n'existe plus. L'écran peut alors expliquer
    #: pourquoi la ligne ne mène nulle part, au lieu de proposer un lien mort.
    student_deleted: bool = False
    #: `True` quand l'inscription reste à valider après ce versement.
    #:
    #: C'est le serveur qui le dit, comme pour `action_url` : il connaît le
    #: statut, l'écran ne l'a pas. Sans ce champ, la caisse ne pourrait que
    #: proposer « Valider » au hasard et laisser le serveur refuser, ce qui
    #: revient à annoncer une action qui n'existe pas.
    enrollment_awaiting_validation: bool = False
    #: Reste à payer en argent sur l'inscription, versements réels déduits,
    #: calculé par le serveur au moment de la réponse. Renseigné par
    #: l'encaissement, y compris quand il rend un versement déjà écrit : l'écran
    #: n'a jamais à le recalculer, donc jamais à le décompter deux fois.
    enrollment_remaining_after: float | None = None
    # Nouveaux champs (refactor 2026-05-17)
    allocations: list[PaymentAllocationResponse] = []


class CashierOption(BaseModel):
    """Un compte ayant déjà encaissé — de quoi remplir le filtre « Encaissé par »."""

    id: int
    name: str


class PaymentListResponse(BaseModel):
    items: list[PaymentResponse]
    total: int
    page: int
    size: int


class PaymentSummaryResponse(BaseModel):
    """Les chiffres du tableau de bord, et ce qu'ils recouvrent exactement.

    `total_expected`, `total_paid` et `completion_rate` parlent de la même
    dette : les frais obligatoires encore dus, et l'argent imputé sur eux. Ils
    se comparent entre eux, et ils disent la même chose que la fiche de chaque
    élève.

    `total_pending`, `total_cancelled` et `payment_count` comptent des
    versements, pas des dettes — versements orphelins compris, pour ne pas
    dire moins que le bordereau de caisse du jour. Ils ne se comparent pas à
    `total_expected`.

    Pour un caissier, tout ce qui compte des versements est ramené à sa
    propre caisse, et le recouvrement n'est pas servi du tout.
    """

    #: Vide pour un appelant cloisonne sur sa caisse : le recouvrement est un
    #: chiffre d'ecole, il ne se restreint pas a une personne. Vide et non zero,
    #: parce qu'un zero se lirait « rien n'est du ».
    total_expected: float | None
    total_paid: float
    total_pending: float
    total_cancelled: float
    payment_count: int
    completion_rate: float | None
    # Montant effectivement encaissé parmi les versements du périmètre visible,
    # indépendamment du recouvrement annuel des frais obligatoires.
    total_collected: float = 0.0


# ---------------------------------------------------------------------------
# Allocation preview (UX caissier — appelle avant de submit)
# ---------------------------------------------------------------------------


class AllocationPreviewLine(BaseModel):
    """Une ligne du preview : combien irait à ce frais."""

    enrollment_fee_id: int
    fee_category_name: str
    #: Ce que ce frais ouvre a la famille. Repris de la categorie : sans lui,
    #: l'ecran affiche un montant sans jamais dire ce qu'il achete.
    fee_category_entitlements: list[FeeEntitlement] = Field(default_factory=list)
    fee_category_priority: int
    fee_total: Decimal
    fee_paid_before: Decimal
    #: Reste encaissable avant ce versement. Zero des que la ligne n'est plus
    #: due en argent (exoneree, deposee en nature) : le client affiche ce
    #: nombre au lieu de rejouer la regle qui le produit.
    cash_remaining_before: Decimal
    #: Ce que le caissier a nomme lui-meme sur ce frais, zero s'il a laisse
    #: faire la cascade. `allocated - directed` est donc la part cascadee.
    directed: Decimal = Decimal("0")
    allocated: Decimal
    fee_paid_after: Decimal
    status_after: str


class AllocationPreviewProblem(BaseModel):
    """Ce qui empêche d'enregistrer, et sur quelle ligne le dire.

    `enrollment_fee_id` est `null` quand le problème porte sur la répartition
    entière : l'écran l'affiche alors au-dessus de la liste et non sous une
    ligne.
    """

    enrollment_fee_id: int | None = None
    message: str


class AllocationPreviewRequest(BaseModel):
    """Corps du preview : le montant, et la répartition que le caissier tape.

    Le preview prend un corps et non des paramètres d'URL parce que la
    répartition est une liste. Il n'écrit rien.
    """

    amount: Decimal = Field(gt=0)
    #: Mêmes règles que l'enregistrement, et pour cause : c'est la même
    #: fonction qui les vérifie. Absente ou vide, l'aperçu montre la cascade.
    allocations: list[PaymentAllocationItem] = Field(default_factory=list, max_length=50)


class AllocationPreviewResponse(BaseModel):
    """Réponse du preview POST /enrollments/{id}/payments/preview."""

    enrollment_id: int
    amount: Decimal
    total_remaining_before: Decimal
    total_remaining_after: Decimal
    #: Somme nommée par le caissier, et somme placée par la cascade. Les deux
    #: viennent du serveur : l'écran n'additionne rien lui-même.
    directed_total: Decimal = Decimal("0")
    cascaded_total: Decimal = Decimal("0")
    surplus: Decimal
    can_record: bool
    reject_reason: str | None
    #: Vide quand la répartition est honorable. Non vide, `can_record` est faux
    #: et aucune ligne ne porte d'allocation : on ne montre pas une répartition
    #: que la caisse refuserait. `directed` continue en revanche d'être rendu,
    #: c'est l'écho de la demande et non une imputation : un écran qui l'effacerait
    #: nierait ce que le caissier vient de taper.
    problems: list[AllocationPreviewProblem] = Field(default_factory=list)
    lines: list[AllocationPreviewLine]


# ---------------------------------------------------------------------------
# Moyens de paiement disponibles pour l'appelant
# ---------------------------------------------------------------------------


class PaymentMethodOption(BaseModel):
    """Une entrée du sélecteur d'encaissement."""

    key: str
    label: str


class PaymentMethodListResponse(BaseModel):
    """Ce que l'appelant peut saisir, déjà dans l'ordre d'affichage.

    L'ordre vient du serveur et suit la fréquence réelle au guichet ; l'écran
    n'a pas à le recalculer, et surtout pas à le retrier alphabétiquement.
    """

    items: list[PaymentMethodOption]


# ---------------------------------------------------------------------------
# Le point sur une categorie de frais
# ---------------------------------------------------------------------------


class CategoryLedgerRowResponse(BaseModel):
    """Un eleve, et ou il en est sur cette categorie."""

    model_config = ConfigDict(from_attributes=True)

    enrollment_id: int
    student_id: int
    first_name: str
    last_name: str
    student_matricule: str | None = None
    class_name: str = ""
    status: str
    due: Decimal
    #: Entre en argent sur la periode demandee.
    paid: Decimal
    #: `null` quand l'appelant ne lit pas toutes les caisses : ce qui reste du
    #: ne se calcule pas sur une seule, et l'absence vaut mieux qu'un faux.
    remaining: Decimal | None = None
    deposited_at: datetime | None = None


class CategoryLedgerResponse(BaseModel):
    """Le document : ce qui est entre, ce qui manque, et par qui."""

    model_config = ConfigDict(from_attributes=True)

    category_id: int
    category_name: str
    #: Faux, le bloc « en nature » n'a pas lieu d'etre affiche.
    accepts_in_kind: bool
    class_name: str
    date_from: datetime | None = None
    date_to: datetime | None = None
    #: Faux, le document ne porte que la caisse de l'appelant et tait les impayes.
    consolide: bool

    #: Inscriptions ouvertes du perimetre. Ce n'est pas de l'argent : ce
    #: chiffre ne se cloisonne pas, et il est rendu meme sans le droit de lire
    #: toutes les caisses.
    effectif_perimetre: int
    #: Ceux qu'aucune ligne de frais de cette categorie ne couvre. Ils sont
    #: absents de `lignes`, et les ignorer faisait retrecir le denominateur
    #: du document sans que rien ne le dise.
    eleves_sans_ligne: int

    eleves_en_argent: int
    total_en_argent: Decimal
    depots_en_nature: int
    eleves_restant_du: int | None = None
    total_restant_du: Decimal | None = None

    #: Ce que les lignes demandent encore en argent — exonerees et deposees en
    #: nature exclues. `null` sans le droit de lire toutes les caisses : c'est
    #: le denominateur du recouvrement, et le recouvrement se lit sur tout
    #: l'argent recu.
    total_attendu: Decimal | None = None
    #: De 0 a 100, une decimale. `null` sans ce droit, et `null` aussi quand
    #: rien n'est attendu : un taux sans denominateur n'est pas zero.
    taux_recouvrement: float | None = None
    #: Le nombre de lignes par etat, sur le perimetre entier — jamais sur la
    #: page. `null` sans le droit de lire toutes les caisses.
    compteurs: dict[str, int] | None = None

    #: Les filtres de liste appliques, pour que l'ecran et le document puissent
    #: dire ce qu'ils montrent.
    etat_filtre: str | None = None
    recherche: str | None = None
    #: Vrai quand la recherche exacte n'a rien rendu et que la liste vient du
    #: repechage flou. L'ecran doit le dire, sinon des fiches approchantes se
    #: lisent comme la reponse a ce qu'on a tape.
    recherche_approchee: bool = False
    #: Lignes retenues par le filtre sur le perimetre, avant pagination.
    total_lignes: int
    page: int
    size: int
    #: Rempli quand le plafond a coupe. `null` quand rien n'a ete ampute :
    #: tourner une page n'est pas une troncature.
    truncated_from: int | None = None

    lignes: list[CategoryLedgerRowResponse]


# ---------------------------------------------------------------------------
# La vue d'ensemble : quel frais rentre mal, avant d'en avoir choisi un
# ---------------------------------------------------------------------------


class FeeCategoryOverviewRowResponse(BaseModel):
    """Une categorie de frais, et comment elle rentre."""

    model_config = ConfigDict(from_attributes=True)

    category_id: int
    category_name: str
    #: Faux, le compte de depots n'a pas lieu d'etre affiche sur cette carte.
    accepts_in_kind: bool
    #: Un frais facultatif qui rentre mal n'appelle pas la meme relance qu'une
    #: scolarite : l'ecran doit pouvoir le dire sans reposer la question.
    is_mandatory: bool

    #: Combien d'inscriptions du perimetre cette categorie facture, et combien
    #: elle en laisse de cote. Ce sont des inscriptions, pas de l'argent : ces
    #: deux chiffres ne se cloisonnent pas.
    eleves_factures: int
    eleves_sans_ligne: int

    #: Ce qui est ENTRE : cloisonne par caisse, borne par la periode.
    eleves_en_argent: int
    total_en_argent: Decimal
    depots_en_nature: int

    #: L'outil de recouvrement, qui se lit sur tout l'argent recu. `null` sans
    #: `payments:read:all` — absent plutot que faux, et jamais mis a zero : un
    #: zero se lirait comme un solde.
    eleves_restant_du: int | None = None
    total_restant_du: Decimal | None = None
    total_attendu: Decimal | None = None
    #: De 0 a 100, une decimale — la convention du tableau de bord. `null`
    #: aussi quand rien n'est attendu : un taux sans denominateur n'existe pas.
    taux_recouvrement: float | None = None
    #: Le nombre de lignes par etat, sur le perimetre entier.
    compteurs: dict[str, int] | None = None


class FeeCategoryOverviewResponse(BaseModel):
    """Le perimetre lu, et une ligne par categorie facturee."""

    model_config = ConfigDict(from_attributes=True)

    academic_year_id: int
    class_id: int | None = None
    class_name: str
    date_from: datetime | None = None
    date_to: datetime | None = None
    #: Faux, chaque ligne ne porte que la caisse de l'appelant et tait le du.
    consolide: bool

    #: Les inscriptions ouvertes du perimetre : le denominateur commun a
    #: toutes les categories. Ce n'est pas de l'argent, il ne se cloisonne pas.
    effectif_perimetre: int

    #: Dans l'ordre d'imputation configure par l'ecole, jamais dans celui du
    #: taux : l'ordre des cartes ne doit pas dependre des droits du lecteur.
    #: Trier par ce qui va mal est un geste d'ecran, sur des chiffres deja la.
    categories: list[FeeCategoryOverviewRowResponse]


class JournalDimensionOption(BaseModel):
    id: int
    name: str
    detail: str | None = None


class JournalDimensionPage(BaseModel):
    items: list[JournalDimensionOption]
    total: int
    page: int
    size: int
