"""Celery application — broker, backend Redis, et ordonnanceur."""

from celery import Celery
from celery.schedules import crontab

from app.core.config import settings
from app.core.datetimes import school_time_as_utc

celery_app = Celery(
    "klassci",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.tasks.timetable_tasks",
        "app.tasks.audit_tasks",
        "app.tasks.cash_tasks",
        "app.tasks.handoff_tasks",
        "app.tasks.trash_tasks",
        "app.tasks.reminder_tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    result_expires=3600,  # 1 heure
)

# Ordonnanceur. Celery tourne en UTC (`timezone` ci-dessus), l'école vit dans
# `SCHOOL_TIMEZONE` : l'heure du balayage est donc TRADUITE, pas écrite en dur.
# La Côte d'Ivoire étant à GMT+0, cela donne aujourd'hui 00:10 UTC — mais une
# école d'un autre fuseau décalera l'ordonnanceur sans qu'on y touche, au lieu
# de voir le balayage tomber en plein service de guichet.
#
# Dix minutes après minuit et non minuit pile : un versement saisi à 23h59 doit
# être committé avant qu'on fige le théorique de sa journée.
_SWEEP_HOUR_UTC, _SWEEP_MINUTE_UTC = school_time_as_utc(0, 10)

# Suppression automatique de la corbeille : une demi-heure après la clôture de
# caisse, à une heure où l'école ne saisit plus rien. Même conversion d'heure.
_TRASH_HOUR_UTC, _TRASH_MINUTE_UTC = school_time_as_utc(0, 30)

celery_app.conf.beat_schedule = {
    "cash-close-stale-sessions": {
        "task": "cash.close_stale_sessions_all_tenants",
        "schedule": crontab(hour=_SWEEP_HOUR_UTC, minute=_SWEEP_MINUTE_UTC),
    },
    "trash-sweep-daily": {
        "task": "trash.sweep_all_tenants",
        "schedule": crontab(hour=_TRASH_HOUR_UTC, minute=_TRASH_MINUTE_UTC),
    },
    # Relances d'impayés. Les heures d'envoi sont celles de chaque école : la
    # tâche passe souvent et ne fait rien en dehors.
    "reminders-send": {
        "task": "reminders.send_all_tenants",
        "schedule": crontab(minute="*/10"),
    },
    # Le sas des dépôts par téléphone, balayé au quart d'heure et non la nuit.
    #
    # Une session vit dix minutes ; un fichier qu'aucun opérateur n'a confirmé
    # n'appartient déjà plus à personne au bout de vingt. Attendre minuit
    # laisserait une journée d'inscriptions de photos d'élèves sur le volume,
    # sans session pour les désigner ni écran pour les montrer. Le balayage ne
    # coûte qu'un parcours de dossier : sa fréquence n'a pas à être avare.
    #
    # Pas d'heure d'école ici, contrairement à la clôture de caisse : rien dans
    # ce geste ne dépend du fuseau de l'établissement.
    "handoff-sweep-staged": {
        "task": "handoff.sweep_staged",
        "schedule": crontab(minute="*/15"),
    },
}
