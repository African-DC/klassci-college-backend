"""Modèles utilisateurs : User, profils (Staff, Teacher), Student, Parent."""

from __future__ import annotations

import enum
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.core.database import Base
from app.core.names import compact
from app.models.archivable import ArchivableMixin
from app.models.base import TimestampMixin, ValueEnum

if TYPE_CHECKING:
    from app.models.enrollment import Enrollment
    from app.models.grade import Grade
    from app.models.notification import Notification
    from app.models.permission import UserRole


class UserRoleEnum(str, enum.Enum):
    """Rôle fonctionnel de l'utilisateur dans la plateforme."""

    ADMIN = "admin"
    TEACHER = "teacher"
    STAFF = "staff"
    STUDENT = "student"
    PARENT = "parent"
    SUPER_ADMIN = "super_admin"


class Genre(str, enum.Enum):
    M = "M"
    F = "F"


# ---------------------------------------------------------------------------
# User (compte de connexion)
# ---------------------------------------------------------------------------


class User(Base, TimestampMixin):
    """Compte de connexion — toute personne pouvant se connecter à la plateforme."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(
        ValueEnum(UserRoleEnum, name="user_role"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Vrai quand le compte a un mot de passe temporaire (création par un admin
    # ou réinitialisation) : l'utilisateur doit le changer à la 1re connexion.
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Relations
    staff_profile: Mapped[StaffProfile | None] = relationship(back_populates="user", uselist=False)
    teacher_profile: Mapped[TeacherProfile | None] = relationship(
        back_populates="user", uselist=False
    )
    student_profile: Mapped[Student | None] = relationship(back_populates="user", uselist=False)
    parent_profile: Mapped[Parent | None] = relationship(back_populates="user", uselist=False)
    roles: Mapped[list[UserRole]] = relationship(back_populates="user")
    notifications: Mapped[list[Notification]] = relationship(back_populates="user")


# ---------------------------------------------------------------------------
# Profils métier
# ---------------------------------------------------------------------------


class StaffProfile(Base, TimestampMixin, ArchivableMixin):
    """Profil personnel administratif."""

    __tablename__ = "staff_profiles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    position: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Réclamés nommément par le rapport de fin de trimestre de la DEEP.
    # Un censeur ou un directeur des études enseigne souvent quelques heures :
    # il porte donc lui aussi une autorisation d'enseigner.
    cnps_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    teaching_authorization_number: Mapped[str | None] = mapped_column(String(50), nullable=True)

    user: Mapped[User] = relationship(back_populates="staff_profile")


class TeacherContract(str, enum.Enum):
    """Type de contrat d'un enseignant, tel que la DRENA le distingue.

    Le rapport de fin de trimestre en fait une synthese obligatoire : sans
    cette information, deux de ses tableaux restent vierges.
    """

    PERMANENT = "permanent"
    VACATAIRE = "vacataire"
    FONCTIONNAIRE = "fonctionnaire"


class TeacherProfile(Base, TimestampMixin, ArchivableMixin):
    """Profil enseignant."""

    __tablename__ = "teacher_profiles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    speciality: Mapped[str | None] = mapped_column(String(150), nullable=True)
    # Reclames par la synthese DRENA. `None` tant que l'ecole ne les a pas
    # saisis : on ne devine ni le sexe ni le contrat de quelqu'un.
    genre: Mapped[str | None] = mapped_column(String(1), nullable=True)
    contract_type: Mapped[str | None] = mapped_column(
        ValueEnum(TeacherContract, name="teacher_contract"), nullable=True
    )
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Réclamés nommément par le rapport de fin de trimestre de la DEEP :
    # l'inspection vérifie que chaque enseignant est déclaré à la CNPS et
    # autorisé à enseigner dans le privé.
    cnps_number: Mapped[str | None] = mapped_column(String(50), nullable=True)
    teaching_authorization_number: Mapped[str | None] = mapped_column(String(50), nullable=True)

    user: Mapped[User] = relationship(back_populates="teacher_profile")

    @property
    def display_name(self) -> str:
        """« Prénom Nom », sans espace parasite."""
        return f"{self.first_name} {self.last_name}".strip()


# ---------------------------------------------------------------------------
# Student
# ---------------------------------------------------------------------------


class Student(Base, TimestampMixin, ArchivableMixin):
    """Profil élève — peut ou non avoir un compte User."""

    __tablename__ = "students"
    __table_args__ = (
        Index("ix_students_spotlight_last", "archived_at", "last_name_key", "first_name_key", "id"),
        Index(
            "ix_students_spotlight_first", "archived_at", "first_name_key", "last_name_key", "id"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    # La forme comparable des deux noms : sans accent, sans apostrophe, sans
    # espace. Elle est ce que la recherche de doublons interroge.
    #
    # Elle est stockee, pas calculee a la lecture. Le repliage vivait avant
    # dans la requete : 54 replace() imbriques, repliques quatre fois dans le
    # meme arbre — 216 appels dans le SQL compile. Cette requete etait
    # illisible, inutilisable par un index, et la CI l'a refusee net le
    # 2026-08-27 (run 33086041547) : sqlite3.OperationalError, parser stack
    # overflow, vingt tests tombes. Elle passe pourtant sur d'autres builds
    # de SQLite, dont celui du poste de dev — la pile d'analyse grandit
    # dynamiquement chez les uns et pas chez les autres. Le repliage etait
    # donc au bord d'une limite qui depend de la machine.
    #
    # Ce n'est pas la meilleure raison de stocker cette forme, seulement la
    # plus bruyante. La vraie : le repliage vivait en DEUX exemplaires, un en
    # SQL et un en Python, qui avaient fini par ne plus dire la meme chose —
    # une fiche enregistree avec une ligature restait introuvable. Ecrite a
    # l'ecriture, la regle ne peut plus diverger d'elle-meme.
    #
    # Pas de `default` Python : la migration retire le defaut serveur pour
    # qu'un INSERT sans cle echoue durement. Un defaut ORM le rouvrirait,
    # l'ORM incluant ses defauts dans chaque INSERT.
    #
    # 200 et non 100 : `compact()` peut allonger, une ligature devenant deux
    # lettres.
    last_name_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    first_name_key: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    birth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Lieu de naissance : sur toute piece officielle ivoirienne un eleve est
    # identifie par « ne(e) le ... a ... ». Distinct de `city`/`commune`, qui
    # sont le domicile actuel : un eleve ne a Bouake et habitant Cocody n'est
    # pas « ne a Cocody ». Facultatif, les anciens dossiers ne le portent pas.
    birth_place: Mapped[str | None] = mapped_column(String(150), nullable=True)
    genre: Mapped[str | None] = mapped_column(ValueEnum(Genre, name="genre"), nullable=True)
    # Nationalité en clair (« Ivoirienne »), demandée par la fiche de
    # renseignements. Facultative : les anciens dossiers ne la portent pas.
    nationality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # `NOCASE` sur SQLite seulement : MySQL applique deja la collation de la
    # table, `utf8mb4_unicode_ci`, qui compare sans tenir compte de la casse
    # (verifie sur la production). La variante rend la base de test fidele a
    # celle de production, au lieu d'obliger la requete a envelopper la colonne
    # dans un `lower()` — ce qui interdisait l'usage de cet index unique,
    # justement sur le chemin le plus sur de la detection de doublon.
    enrollment_number: Mapped[str | None] = mapped_column(
        String(50).with_variant(String(50, collation="NOCASE"), "sqlite"),
        nullable=True,
        unique=True,
        index=True,
    )
    photo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    commune: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Etablissement d'origine et numero de la decision de transfert : les deux
    # seules informations que la demande de dossier scolaire ne peut pas
    # deviner. Sans elles, le secretariat retape l'adresse du college
    # precedent a chaque demande, avec les fautes que cela suppose.
    previous_school: Mapped[str | None] = mapped_column(String(200), nullable=True)
    transfer_decision_number: Mapped[str | None] = mapped_column(String(60), nullable=True)

    @validates("last_name", "first_name")
    def _tenir_la_forme_comparable(self, champ: str, valeur: str) -> str:
        """Maintenir la cle de recherche a chaque ecriture du nom.

        Ici, et pas dans les appelants : un eleve s'ecrit depuis la creation
        manuelle, depuis l'import CSV et depuis l'inscription, et une cle
        oubliee dans un seul de ces chemins rend l'eleve introuvable — donc
        creable une seconde fois, avec une seconde ardoise.
        """
        setattr(self, f"{champ}_key", compact(valeur))
        return valeur

    user: Mapped[User | None] = relationship(back_populates="student_profile")
    parents: Mapped[list[ParentStudent]] = relationship(back_populates="student")
    enrollments: Mapped[list[Enrollment]] = relationship(back_populates="student")
    grades: Mapped[list[Grade]] = relationship(back_populates="student")


# ---------------------------------------------------------------------------
# Parent
# ---------------------------------------------------------------------------


class ParentRelationship(str, enum.Enum):
    FATHER = "father"
    MOTHER = "mother"
    GUARDIAN = "guardian"
    OTHER = "other"


class Parent(Base, TimestampMixin, ArchivableMixin):
    """Profil parent / tuteur légal."""

    __tablename__ = "parents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    commune: Mapped[str | None] = mapped_column(String(100), nullable=True)

    user: Mapped[User | None] = relationship(back_populates="parent_profile")
    children: Mapped[list[ParentStudent]] = relationship(back_populates="parent")


class ParentStudent(Base):
    """Table de liaison Parent ↔ Student (many-to-many)."""

    __tablename__ = "parent_students"
    __table_args__ = (UniqueConstraint("parent_id", "student_id"),)

    parent_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("parents.id", ondelete="CASCADE"), primary_key=True
    )
    student_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("students.id", ondelete="CASCADE"), primary_key=True
    )
    relationship_type: Mapped[str] = mapped_column(
        ValueEnum(ParentRelationship, name="parent_relationship"),
        nullable=False,
        default=ParentRelationship.GUARDIAN,
    )

    parent: Mapped[Parent] = relationship(back_populates="children")
    student: Mapped[Student] = relationship(back_populates="parents")
