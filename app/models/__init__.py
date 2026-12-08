"""app/models — importe tous les modèles pour enregistrer leurs tables dans Base.metadata.

L'ordre d'import respecte les dépendances FK :
  base → academic → user → enrollment → fee → timetable → grade → attendance → permission → notification → message → audit
"""

# Dépendances de base (pas de FK vers d'autres modèles de ce package)
from app.models.academic import (  # noqa: F401
    AcademicYear,
    Class,
    Level,
    Room,
    SchoolSettings,
    Series,
    Subject,
    Trimester,
)

# Présences
from app.models.attendance import (  # noqa: F401
    AttendanceContext,
    AttendanceEntityType,
    AttendanceRecord,
    AttendanceSource,
    AttendanceStatus,
    TeacherAttendanceStatus,
    TeacherSessionAttendance,
)

# Audit log (défini dans app.core.audit, re-exporté ici)
from app.models.audit import AuditAction, AuditLog  # noqa: F401

# Session de caisse (journée de guichet d'un caissier)
from app.models.cash_session import CashSession, CashSessionStatus  # noqa: F401

# Enseignant retenu par classe et par matière
from app.models.class_subject_teacher import ClassSubjectTeacher  # noqa: F401
from app.models.collection import CollectionEvent  # noqa: F401

# Données propres au rapport de fin de trimestre de la DEEP
from app.models.deep_report import (  # noqa: F401
    ClassVisit,
    Scholarship,
    ScholarshipKind,
    StudentTransfer,
    TeacherTraining,
    TransferKind,
)

# Émissions de documents officiels (vérification publique)
from app.models.document_issuance import DocumentIssuance  # noqa: F401

# Inscriptions
from app.models.enrollment import (  # noqa: F401
    Document,
    Enrollment,
    EnrollmentStatus,
    StudentOption,
)

# Frais et paiements
from app.models.fee import (  # noqa: F401
    EnrollmentFee,
    EnrollmentFeeStatus,
    FeeCategory,
    FeeVariant,
    OptionalFeeOption,
    Payment,
    PaymentMethod,
    PaymentStatus,
)
from app.models.fee_discount import EnrollmentFeeDiscount  # noqa: F401
from app.models.funding import FundingCategory, FundingOrganization  # noqa: F401

# Notes et bulletins
from app.models.grade import (  # noqa: F401
    COUNTED_GRADE_STATUSES,
    STICKY_GRADE_STATUSES,
    Bulletin,
    CouncilDecision,
    CouncilMinutes,
    CouncilStudentDecision,
    Evaluation,
    EvaluationType,
    Grade,
    GradeStatus,
    Mention,
    SubjectAverage,
)

# Tranches de paiement (grille standard + échéancier négocié)
from app.models.installment import EnrollmentInstallment, FeeInstallment  # noqa: F401

# Messagerie interne
from app.models.message import Message  # noqa: F401

# Notifications
from app.models.notification import (  # noqa: F401
    Notification,
    NotificationChannel,
    NotificationTemplate,
    NotificationType,
)

# Rôles et permissions
from app.models.permission import (  # noqa: F401
    Permission,
    Role,
    RolePermission,
    UserRole,
)

# Personal Access Tokens (CLI / agents)
from app.models.personal_access_token import PersonalAccessToken  # noqa: F401
from app.models.reminder import FeeReminder, ReminderPolicy  # noqa: F401

# Vie scolaire (convocations, autorisations de rattrapage)
from app.models.school_life import (  # noqa: F401
    ParentSummons,
    RetakeAuthorization,
    RetakeAuthorizationEvaluation,
    SummonsOutcome,
)

# Enseignants par matière (plusieurs par niveau)
from app.models.subject_teacher import SubjectTeacher  # noqa: F401

# Incidents de support — base propre à chaque établissement
from app.models.support_incident import SupportIncident, SupportIncidentEvent  # noqa: F401

# Emploi du temps
from app.models.timetable import (  # noqa: F401
    DayOfWeek,
    TeacherAvailability,
    Timetable,
    TimetableSlot,
)
from app.models.trash_purge import TrashPurgeWarning  # noqa: F401

# Utilisateurs et profils
from app.models.user import (  # noqa: F401
    Genre,
    Parent,
    ParentRelationship,
    ParentStudent,
    StaffProfile,
    Student,
    TeacherProfile,
    User,
    UserRoleEnum,
)
