"""Le texte d'une relance."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import fcfa
from app.models.academic import SchoolSettings
from app.models.enrollment import Enrollment
from app.models.reminder import ReminderPolicy
from app.models.user import Student


async def first_name_of(db: AsyncSession, enrollment_id: int) -> str:
    stmt = (
        select(Student.first_name)
        .join(Enrollment, Enrollment.student_id == Student.id)
        .where(Enrollment.id == enrollment_id)
    )
    return (await db.execute(stmt)).scalar_one()


def variables(school: SchoolSettings, first_name: str, amount: Decimal) -> dict[str, str]:
    """Le prénom seul : le responsable sait de qui on parle, un tiers beaucoup moins."""
    return {"eleve": first_name, "montant": fcfa(amount), "ecole": school.school_name or "L'école"}


def render(policy: ReminderPolicy, school: SchoolSettings, first_name: str, amount: Decimal) -> str:
    text = policy.message
    for name, value in variables(school, first_name, amount).items():
        text = text.replace(f"{{{name}}}", value)
    return text
