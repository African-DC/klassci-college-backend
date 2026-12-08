"""KLASSCI Collège — Backend API.

Point d'entrée de l'application FastAPI.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.archive_filter import register_archive_filter
from app.core.config import settings
from app.core.exceptions import UnexpectedErrorMiddleware, register_exception_handlers
from app.core.middleware import TenantMiddleware
from app.core.sentry import init_sentry
from app.core.uploads import UPLOAD_ROOT, ensure_upload_dirs
from app.routers.accounts import router as accounts_router
from app.routers.admin import router as admin_router
from app.routers.admin_subject_teachers import router as admin_subject_teachers_router
from app.routers.archive import router as archive_router
from app.routers.arrears_policy import router as arrears_policy_router
from app.routers.attachments import router as attachments_router
from app.routers.attendance import router as attendance_router
from app.routers.audit import router as audit_router
from app.routers.auth import router as auth_router
from app.routers.cash_sessions import router as cash_sessions_router
from app.routers.class_documents import router as class_documents_router
from app.routers.class_information_sheet import router as class_information_sheet_router
from app.routers.class_subject_teachers import router as class_subject_teachers_router
from app.routers.council import router as council_router
from app.routers.dashboard import router as dashboard_router
from app.routers.deep_report import router as deep_report_router
from app.routers.dren_stats import router as dren_stats_router
from app.routers.duplicates import router as duplicates_router
from app.routers.enrollment_closures import router as enrollment_closures_router
from app.routers.enrollment_in_kind import router as enrollment_in_kind_router
from app.routers.enrollment_options import router as enrollment_options_router
from app.routers.enrollment_payments import router as enrollment_payments_router
from app.routers.enrollment_profile import router as enrollment_profile_router
from app.routers.enrollments import router as enrollments_router
from app.routers.fee_discounts import router as fee_discounts_router
from app.routers.fees import router as fees_router
from app.routers.funding_catalog import router as funding_catalog_router
from app.routers.funding_policy import router as funding_policy_router
from app.routers.grades import router as grades_router
from app.routers.installments import router as installments_router
from app.routers.leave import admin_router as leave_admin_router
from app.routers.leave import self_router as leave_self_router
from app.routers.mailpulse import router as mailpulse_router
from app.routers.mailpulse_public import router as mailpulse_public_router
from app.routers.notifications import router as notifications_router
from app.routers.parent_portal import router as parent_portal_router
from app.routers.payment_method_settings import router as payment_method_settings_router
from app.routers.payments import router as payments_router
from app.routers.performance import admin_router as performance_admin_router
from app.routers.performance import teacher_router as performance_teacher_router
from app.routers.profile import router as profile_router
from app.routers.promotions import router as promotions_router
from app.routers.public_upload_handoff import router as public_upload_handoff_router
from app.routers.public_verify import router as public_verify_router
from app.routers.receivables import router as receivables_router
from app.routers.reminders import router as reminders_router
from app.routers.reports import router as reports_router
from app.routers.retakes import missed_evaluations_router
from app.routers.retakes import router as retakes_router
from app.routers.schedule_events import router as schedule_events_router
from app.routers.school_life_documents import router as school_life_documents_router
from app.routers.search import router as search_router
from app.routers.student_documents import router as student_documents_router
from app.routers.student_portal import router as student_portal_router
from app.routers.summons import router as summons_router
from app.routers.super_admin import router as super_admin_router
from app.routers.support_incidents import router as support_incidents_router
from app.routers.teacher_attendance import admin_router as teacher_attendance_admin_router
from app.routers.teacher_attendance import teacher_router as teacher_attendance_teacher_router
from app.routers.teacher_documents import router as teacher_documents_router
from app.routers.teacher_portal import router as teacher_portal_router
from app.routers.timetable import availability_router, teachers_router
from app.routers.timetable import router as timetable_router
from app.routers.upload_handoff import router as upload_handoff_router
from app.routers.whats_new import router as whats_new_router
from app.utils.handoff_storage import ensure_handoff_dir

# Sentry must be initialized BEFORE FastAPI() so its middleware attaches.
# No-op if SENTRY_DSN is empty.
init_sentry()

app = FastAPI(
    title=settings.APP_NAME,
    description="API de gestion scolaire multi-tenant",
    version="1.0.0",
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
)

# --- Static files (uploads) ---
# La racine vient de `app.core.uploads` : un seul endroit la définit, et le
# montage suit automatiquement le volume persistant configuré par l'environnement.
# `check_dir=False` : la racine peut être absente au démarrage (poste de dev,
# intégration continue) sans empêcher l'API entière de se lancer.
ensure_upload_dirs()
app.mount("/uploads", StaticFiles(directory=UPLOAD_ROOT, check_dir=False), name="uploads")

# --- Sas de dépôt (photo reçue d'un téléphone, pas encore validée) ---
# Le dossier est créé ici, et il s'arrête là : AUCUN `app.mount` ne le sert.
# Le montage ci-dessus est un `StaticFiles` sans authentification ni
# cloisonnement de tenant ; la photo d'un mineur que personne n'a encore
# regardée n'a rien à y faire. Son seul chemin de lecture est un endpoint
# authentifié. Voir `app/utils/handoff_storage.py`.
ensure_handoff_dir()

# --- Middleware (ordre : dernier ajouté = premier exécuté) ---
# TenantMiddleware ajouté en 1er → s'exécute en dernier (inner layer)
# UnexpectedErrorMiddleware en 2ème → couvre le routage ET la résolution tenant
# CORSMiddleware ajouté en 3ème → s'exécute en premier (outer layer)
# Ainsi les preflight CORS sont traités avant la résolution tenant, et une
# panne imprévue ressort avec ses en-têtes CORS, donc lisible par le navigateur.
app.add_middleware(TenantMiddleware)
app.add_middleware(UnexpectedErrorMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Handlers d'exception ---
register_exception_handlers(app)
# Les fiches mises a la corbeille disparaissent de toutes les lectures.
register_archive_filter()

# --- Routers ---
app.include_router(duplicates_router)
app.include_router(teacher_documents_router)
app.include_router(admin_router)
app.include_router(search_router)
app.include_router(admin_subject_teachers_router)
app.include_router(archive_router)
app.include_router(attachments_router)
app.include_router(attendance_router)
app.include_router(accounts_router)
app.include_router(auth_router)
app.include_router(dashboard_router)
# Avant `enrollments_router` : ses chemins littéraux (`/in-kind-roster`,
# `/fee-variants`) doivent passer avant `/enrollments/{enrollment_id}`.
app.include_router(enrollment_in_kind_router)
app.include_router(enrollment_profile_router)
app.include_router(fee_discounts_router)
app.include_router(enrollments_router)
app.include_router(enrollment_options_router)
app.include_router(class_information_sheet_router)
app.include_router(enrollment_payments_router)
app.include_router(cash_sessions_router)
app.include_router(installments_router)
app.include_router(receivables_router)
app.include_router(reminders_router)
app.include_router(class_documents_router)
app.include_router(class_subject_teachers_router)
app.include_router(fees_router)
app.include_router(grades_router)
app.include_router(leave_self_router)
app.include_router(leave_admin_router)
app.include_router(mailpulse_router)
app.include_router(mailpulse_public_router)
app.include_router(notifications_router)
app.include_router(payments_router)
app.include_router(whats_new_router)
app.include_router(payment_method_settings_router)
app.include_router(funding_catalog_router)
app.include_router(funding_policy_router)
app.include_router(enrollment_closures_router)
app.include_router(arrears_policy_router)
app.include_router(promotions_router)
app.include_router(public_verify_router)
app.include_router(public_upload_handoff_router)
app.include_router(student_portal_router)
app.include_router(parent_portal_router)
app.include_router(teacher_portal_router)
app.include_router(reports_router)
app.include_router(student_documents_router)
app.include_router(school_life_documents_router)
app.include_router(summons_router)
app.include_router(retakes_router)
app.include_router(missed_evaluations_router)
app.include_router(council_router)
app.include_router(deep_report_router)
app.include_router(dren_stats_router)
app.include_router(super_admin_router)
app.include_router(support_incidents_router)
app.include_router(timetable_router)
app.include_router(schedule_events_router)
app.include_router(teachers_router)
app.include_router(availability_router)
app.include_router(teacher_attendance_admin_router)
app.include_router(teacher_attendance_teacher_router)
app.include_router(performance_admin_router)
app.include_router(performance_teacher_router)
app.include_router(profile_router)
app.include_router(audit_router)
app.include_router(upload_handoff_router)


# ---------------------------------------------------------------------------
# Routes de base
# ---------------------------------------------------------------------------


@app.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """Vérification de santé — utilisé par le CI et le load balancer."""
    return {"status": "ok"}
