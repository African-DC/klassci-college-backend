# Confidentialité Spotlight

Les routes POST /admin/search et POST /admin/search/preview ne mettent pas
les noms dans les URL. Les événements Sentry de ces deux routes sont rejetés
avant transmission, erreurs comme transactions, lorsque leur URL est présente.
Les paramètres SQL sont masqués dans les logs et exceptions SQLAlchemy des
moteurs tenants. Aucun nouveau service externe.

Cette protection réduit les informations de diagnostic disponibles sur ces
routes ; elle ne prouve pas à elle seule l'absence de données dans les logs du
proxy, des intégrations de monitoring ou des événements sans URL. Avant pilote,
vérifier le proxy et les collecteurs déployés, avec une recherche fictive,
et confirmer que les corps HTTP ne sont pas enregistrés. Les mesures de
performance doivent utiliser des identifiants techniques et des durées sans
corps de requête, résultat ni nom.

Suggestions : GET /admin/search/suggestions ne renvoie qu’un agrégat de dossiers
actifs de l’année courante, sous les deux droits enrollments:read et
 enrollments:validate. Année absente ou multiple : null. Pas de noms ni d’IDs,
Cache-Control private, no-store, événements Sentry exclus. Le nombre couvre
prospect et en_validation, pas uniquement les dossiers déjà payés.

Historique administratif et agrégat d’absences : droits attendance:read ET
admin:students:read. Les enseignants ordinaires détiennent le premier, pas le
second. Chaque agrégat vérifie indépendamment ses droits ; null si non autorisé,
403 si aucun agrégat autorisé. Le nombre représente les lignes d’absence en
classe enregistrées au jour UTC/Abidjan, pas les élèves uniques ni la couverture
des appels ; même prédicat que l’historique, sans données personnelles.

Lot 24 : pending_evaluation_count requiert grades:read, grades:write et
admin:students:read. Une évaluation de l’année courante compte une seule fois
si au moins une note d’élève non archivé est pending ou retake_allowed. Une
absence avec zéro définitif, une note entered ou une évaluation sans note ne
suffit pas. Année absente/ambiguë : null. Aucune note, ID ni nom transmis.
Ce chiffre n’est pas le total de l’onglet À saisir, dont la règle de progression
est plus large ; le libellé précise le périmètre. Aucun nouvel endpoint.

Le compteur financier exige payments:read ET payments:read:all. Il compte les
lignes du seau impayes (pending/partial) des inscriptions non clôturées de
l’année courante, comme le point par catégorie, sans montant ni identifiant.
Une année absente ou ambiguë donne null. Aucun compteur pour caisse cloisonnée.

## Portail enseignant — lot 30

POST /teacher/search (JWT uniquement, pas de PAT) exige une permission de
lecture timetable:read ou grades:read et un profil enseignant non archivé
lié au compte authentifié. Le fournisseur classes exige timetable:read,
le fournisseur évaluations grades:read. Année courante unique, créneaux
d'emploi du temps actifs ou autonomes (sans en-tête), évaluations détenues
par le profil ; aucun identifiant enseignant fourni par le client. Quatre
résultats par fournisseur, pas de notes, d'élèves ni de coordonnées.
Corps JSON, no-store, exclusion Sentry comme la recherche administrative.

Lot 31 : fournisseur élèves sous attendance:read, uniquement inscriptions
validées non archivées de l'année courante et classes affectées via créneaux
actifs ou autonomes. Recherche par nom ou matricule, sans renvoyer le
matricule, les notes ou les coordonnées. Fournisseur cours sous timetable:read,
créneaux personnels avec matière, classe, jour et horaires. Quatre résultats
par catégorie (16 maximum). Aucun accès administratif ni changement des droits
existants. Tests SQL des affectations, archives, annulations et permissions.
Correction de l'ordre des imports du lot 30 et du jour de la fixture.

Lot 33 : GET /teacher/search/suggestions, JWT et permissions fraîches par
fournisseur, année courante unique, enseignant dérivé du compte. Compteurs
nullable (non autorisé ou année ambiguë), cours hebdomadaires du jour UTC
(heure ivoirienne), évaluations datées au plus tard aujourd'hui avec statut
pending ou retake_allowed, classes du jour sans enregistrement de présence.
Un appel partiel n'est pas déclaré absent ; les cours planifiés ne tiennent
pas encore compte des annulations ponctuelles ni des jours fériés. Aucune
écriture, aucun détail élève, no-store et exclusion Sentry. Tests SQL et
recette inter-tenant attendus.

Lot 34 : exclusion des créneaux chevauchant un ScheduleEvent récurrent
bloquant, de même année et jour, global ou propre à la classe. Le filtre
NOT EXISTS est commun aux compteurs cours et appels ; aucun changement
aux évaluations. Tests SQL : blocage classe, blocage global, événement non
bloquant et frontière horaire. Le modèle actuel ne porte pas de date
ponctuelle ; jours fériés et annulations datées restent hors périmètre.

Lot 35 : POST /parent/search et /student/search JWT uniquement, no-store,
exclusion Sentry. Parent : profil non archivé associé au compte et jointure
ParentStudent, élèves non archivés, quatre résultats maximum. Élève : profil
non archivé associé au compte, notes propres (titre/matière/trimestre sans
valeur), bulletins propres publiés (année/trimestre sans contenu ni URL PDF),
quatre par catégorie. Pas de permission administrative ni ID de dossier
fourni par le client. Les écrans métier restent responsables des contrôles
d'accès et retenues financières. Les bulletins non publiés restent invisibles.

Lot 38 : correction fixture enseignant (user_id obligatoire). Suggestions
familiales JWT/no-store, année courante unique, compteurs scalaires sans
contenu de bulletin. Parent : nombre d'enfants liés non archivés avec
absence enregistrée aujourd'hui, bulletins publiés (retenus inclus, aucune
promesse de téléchargement). Élève : bulletins publiés, évaluations datées
aujourd'hui ou après avec note personnelle associée, créneaux du jour de
l'inscription validée courante hors événements récurrents bloquants.
Pas de calendrier d'échéances financières déduit ni de jour férié inventé.
Exclusion Sentry et tests SQL de séparation des comptes.

Lot 39 : parent, recherche des bulletins publiés des enfants liés et non
archivés (métadonnées seulement), et raccourcis certificat de scolarité /
attestation de fréquentation des enfants avec inscription validée non
archivée de l'année courante. Aucun PDF généré ni registre de sceaux lu ;
les raccourcis ne constituent pas des documents déjà émis ni une garantie
de délivrance. La page existante conserve vérification du lien et retenue
financière. Quatre enfants maximum et quatre bulletins maximum ; pas de
reçu dans cette première tranche. Correction Ruff selon diff réel.

Lot 40 : recherche administrative explicite « reçu <référence> », REC-… ou
 types=["receipt"] dans le POST existant. Permission payments:read fraîche,
 payments:read:all élargit la caisse, sinon cashier_scope filtre received_by.
 Versements completed uniquement, référence préfixe littéral, limite 4.
 Aperçu par ID recontrôlé avec même périmètre ; référence/date/statut seuls,
 aucun montant ni identité, aucun PDF. Les routes historiques GET détail et
 reçu vérifient payments:read mais pas explicitement cashier_scope : ne pas
 introduire de lien direct avant correction et tests dédiés. Navigation vers
 journal existant uniquement, pas de modification des requêtes usuelles.

Lot 41 : GET /payments/{id} et /payments/{id}/receipt appliquent cashier_scope
avec payments:read:all, filtre received_by directement dans la sélection
Payment avant chargement des relations et génération PDF. ID étranger ou
absent : 404 ; pas d'élargissement pour un reçu orphelin. Les appels métier
internes non HTTP gardent leur compatibilité. Les historiques par inscription
et états de frais répondent à un autre besoin métier : audit séparé requis
avant de modifier leur périmètre. Tests de transmission de scope et SQL.

Lot 42 : reçus familles, référence explicite ou « reçus », inscription en
vigueur (tri partagé avec frais), élève et inscription non archivés, paiement
completed et lié à cette inscription. Parent : lien ParentStudent vérifié
sur chaque requête ; élève : identité personnelle. POST /parent/search/receipt
et /student/search/receipt, ID dans le corps, JWT, no-store, exclusion Sentry.
Métadonnées référence/date seulement, sans montant ni PDF ni accès caisse.
Reçus orphelins, annulés, étrangers, inscriptions historiques hors vigueur
exclus. Aucun changement des historiques/états de frais administratifs.

Lot 43 : CI 47412843144 (trois imports), correction c587174 ; E2E
47413089708 : /health 500 dans fastapi.telemetry._asgi, get_logger refuse
les arguments positionnels avec opentelemetry-api 1.46.0. Lot 41 fonctionnel
avec 1.45.3 (47384663414). Épinglage de la version connue fonctionnelle,
à revalider par CI, sans désactiver télémétrie ni contrôle de sécurité.

Lot 44 : téléchargement PDF familial explicite POST /parent/search/receipt/pdf
ou /student/search/receipt/pdf. Même modèle de reçu A4 existant, note de caisse
interne supprimée de la projection familiale. Le SELECT du paiement inclut
l'identité vivante, lien parent-enfant, inscription en vigueur non archivée,
statut completed et référence ; aucune génération avant contrôle. JWT, ID
dans le corps, attachment, no-store et exclusion Sentry. Les routes caisse
ne sont ni réutilisées ni élargies ; annulation, orphelin et autre enfant
refusés avant rendu. Test SQL et contrôle de projection redacted.

Lot 45 : lot 44 vert, 2388 tests, 18 E2E, 700/700 HTTP ; 6/7 P95 (47434350255).
Requêtes contenant un chiffre : RapidFuzz était déjà désactivé. Regrouper
les branches strictes des annuaires autorisés dans un seul UNION ALL borné
(dédupliquer et classer par fournisseur comme avant), classe séparée pour
conserver la collation SQL. Jusqu'à 4 allers-retours annuaires deviennent 1 ;
aucun cache de données ou permission ajouté, aucune requête concurrente sur
AsyncSession. Les recherches textuelles conservent le chemin existant.
Tests d'équivalence SQLite et de permissions ; benchmark MySQL/HTTP à confirmer.

Lot 46 : lot 45 intégration réelle verte (18 E2E, 700/700 HTTP), mais CI
backend 47450163021 bloquée par import patch manquant (F821). Import corrigé.
Ajout de l'équivalence batch/individuel sur MySQL réel aux volumes existants
1k/5k/20k : matricule, préfixe chiffré et classe ; sous-ensemble autorisé.
Pas de nouveau changement du parcours de production tant que la régression
HTTP n'est pas attribuée : les scénarios inchangés ralentissent également.

Lot 47 : lot 46 vert 2390 tests, 18 E2E, 2100/2100 HTTP, 60/60 health.
P95 globaux : 101,48 / 111,37 / 206,12 / 85,22 / 292,28 / 304,38 / 134,39 ms.
4/7 globaux, 3/7 stables sur trois passages (47457136484). Instrumentation
Server-Timing exclusivement APP_ENV=test + SPOTLIGHT_TIMING_ENABLED=true.
Durées de phases permissions, fournisseurs, compteurs et handler total ;
aucun identifiant, nom, paramètre SQL ou résultat. Authentification, middleware,
transport et sérialisation sont hors handler, le résidu n'est pas une mesure
pure d'authentification. Aucun changement de permission ni cache ajouté.

Lot 48 : lot 47 vert 2391 tests, 18 E2E, 2100/2100 HTTP, 60/60 health.
P95 globaux 85,06 / 96,93 / 90,29 / 283,50 / 306,85 / 340,29 / 297,24 ms.
P95 handler 22,87 / 36,39 / 24,01 / 13,47 / 57,92 / 238,38 / 64,73 ms.
Lenteurs hors handler importantes ; phase permissions bornée désormais en SQL
par slugs demandés (même jointure et vérification fraîche, PAT inchangé).
Événements récurrents : recherche explicite « événement <titre> » ou « événements »,
année courante, 4 max, préfixe littéral, permission timetable:read à chaque
recherche et aperçu, sans mutation. L'indexation intégrale PDF est hors MVP
selon epic #587. Mesure réelle et tests restent requis.

Lot 70 : le téléphone d'un parent sert de critère de recherche uniquement pour
un appelant qui a admin:parents:read, à partir de huit chiffres. Il n'est jamais
renvoyé dans la réponse, ni dans l'aperçu. Le total par type ne contient qu'un
nombre. Aucun changement pour les appelants sans ce droit.

