"""Ce qui est parti, ce qui attend, ce qui a échoué."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enrollment import Enrollment
from app.models.reminder import FeeReminder, ReminderStatus
from app.models.user import Parent, Student
from app.schemas.reminder import ReminderList, ReminderRow


async def list_reminders(
    db: AsyncSession,
    *,
    student_id: int | None,
    status: ReminderStatus | None,
    page: int,
    size: int,
) -> ReminderList:
    stmt = (
        select(FeeReminder, Student, Parent)
        .join(Enrollment, Enrollment.id == FeeReminder.enrollment_id)
        .join(Student, Student.id == Enrollment.student_id)
        .join(Parent, Parent.id == FeeReminder.parent_id)
    )
    if student_id is not None:
        stmt = stmt.where(Enrollment.student_id == student_id)
    if status is not None:
        stmt = stmt.where(FeeReminder.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = await db.execute(
        stmt.order_by(FeeReminder.id.desc()).limit(size).offset((page - 1) * size)
    )
    return ReminderList(
        items=[
            ReminderRow(
                id=reminder.id,
                enrollment_id=reminder.enrollment_id,
                student_name=f"{student.last_name} {student.first_name}".strip(),
                parent_name=f"{parent.last_name} {parent.first_name}".strip(),
                channel=reminder.channel,
                status=reminder.status,
                amount=float(reminder.amount),
                outcome=reminder.outcome,
                automatic=reminder.created_by is None,
                created_at=reminder.created_at,
                finished_at=reminder.finished_at,
            )
            for reminder, student, parent in rows.all()
        ],
        total=total,
        page=page,
        size=size,
    )
