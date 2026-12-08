# Spotlight — recette de pertinence et performance

Sur une base MySQL de test migrée (nom se terminant par _test) :

```bash
RUN_MYSQL_TESTS=1 pytest -s -q tests/test_spotlight_mysql.py
pytest -q tests/test_spotlight_search.py tests/test_spotlight_ranking.py
```

Le test MySQL insère 1 000, 5 000 puis 20 000 dossiers synthétiques dans des
transactions annulées, en lots de 1 000. À chaque taille : 50 recherches par
scénario (matricule, faute, préfixe fréquent, nom complet dans les deux ordres),
puis EXPLAIN sur le chemin matricule et les candidats approximatifs.
P50 et P95 sont calculés par rang supérieur (nearest-rank). Le job Tests
publie le rapport texte dans les logs et l’artifact spotlight-benchmark. Aucun nom réel. Les mesures concernent la
fonction de recherche élèves, pas l'API HTTP, ni la latence réseau.

Le classement est déterministe : matricule exact, nom complet, nom/prénom
exact, préfixes, puis similarité RapidFuzz (82/100). En cas de moins de quatre
résultats stricts, un second SELECT préfixé ramène au plus 32 candidats.
Le premier SELECT de chaque fournisseur de personnes est lui aussi plafonné à
32 ; quatre résultats maximum par fournisseur. La limite SQL ne garantit pas
un nombre borné de lignes examinées par MySQL.

Limites : les deux premiers caractères d'au moins un nom doivent être intacts,
les termes courts et ceux contenant des chiffres ne déclenchent pas le fuzzy,
les homonymes nombreux peuvent saturer la présélection, les parents et
enseignants dépendent de la collation SQL pour les préfixes. Les classes ne
passent pas encore par RapidFuzz. Aucun score de rappel ni objectif p95
production n'est déclaré atteint sans mesures.

Recette restante : corpus réaliste avec accents et homonymes, catégories
séparées et combinées, 20 utilisateurs concurrents, p95 HTTP et vérification
des logs et traces. Les tests inter-établissements appartiennent à la recette
Spotlight Integration E2E du frontend.

Pour les intentions de classe, POST /admin/search accepte désormais types: ["class"].
Les autres fournisseurs ne sont pas interrogés. Sans types, les cinq fournisseurs
autorisés restent disponibles. Le filtre ne confère aucun droit.

Baseline HTTP (frontend run 47114971018, backend 5500a66, 20 clients, 20k élèves) :
500/500 requêtes réussies. P95 matricule 161,78 ms ; faute 303,60 ms ; préfixe
298,04 ms ; classe 149,26 ms ; toutes catégories 364,74 ms. Objectif 200 ms
atteint pour deux scénarios sur cinq. La nouvelle résolution groupée des droits
remplace jusqu’à dix lectures par une seule lecture de la matrice par requête
JWT ; aucun cache partagé, PAT inchangés. Rejouer la recette avant de conclure
à un gain. Les lectures de fournisseurs restent séquentielles.

Lot 20 : P95 HTTP préfixe 448,20 puis 423,91 ms après regroupement RBAC.
Le chemin élèves à un mot normalisé sépare le matricule exact, les noms/prénoms
exacts et leurs préfixes dans cinq sous-requêtes bornées (UNION ALL, un aller-retour
SQL). Au plus 129 lignes avant dédoublonnage et classement, quatre résultats
finaux. Les noms exacts ne sont pas évincés par un préfixe populaire. Les index
composés actifs/nom/prénom/id et actifs/prénom/nom/id sont créés par la migration
0093, réversible. Le chemin multi-mots et fuzzy reste inchangé. Le tri d'un
préfixe prénom peut encore nécessiter un filesort ; aucun gain chiffré sans
recette. EXPLAIN du nouveau chemin et régression homonymes ajoutés.
Migration par tenant : sauvegardes vérifiées, migrate_all head avant backend,
worker et beat ; vérifier chaque base. Les anciens index restent en place.

## Lot 27 — coût de l'authentification JWT

La recette HTTP 47216742621 (backend 35242b7) a réussi 700/700 requêtes.
P95 en ms : matricule 162,20 ; faute 285,64 ; préfixe 271,77 ; classe 142,19 ;
toutes catégories 219,34 ; résultats mixtes 315,74 ; suggestions 302,45.
Deux scénarios sur sept respectent la cible. Le benchmark SQL de recherche
ne mesure pas le coût de l'authentification.

Le chemin JWT chargeait User et quatre relations selectinload alors que
seuls email, rôle et statut actif servent à l'identité et à l'audit. La
projection get_auth_identity conserve une lecture tenant-locale fraîche,
la vérification du compte actif, du tenant et du token. Le chemin PAT et
les chargements de profils des services métier restent inchangés. Aucun
cache inter-requêtes, aucune modification des permissions. La baisse de
latence reste à mesurer avec les sept mêmes scénarios HTTP.

## Lot 28 — classement et régression de révocation

Lot 27 : 6/6 E2E et 700/700 HTTP (47222877843), P95 en ms :
94,23 / 105,55 / 307,59 / 78,67 / 161,51 / 349,80 / 121,11.
Cinq scénarios sur sept sous 200 ms, sans preuve de causalité isolée entre runners.
CI backend : un échec sur le simulateur SQL du test de révocation (pas de
one_or_none), 2366 réussis. Le simulateur renvoie la projection fraîche
sans modifier le scénario d'authentification avant/après suppression.
Le classement calcule les clés normalisées et l'éligibilité fuzzy une fois
par requête, puis chaque nom une fois par candidat, et conserve les scores,
le départage, les limites et les permissions. La construction du SELECT fuzzy
est différée jusqu'à son utilisation. Aucun cache partagé ni changement de
normalisation. Retest des sept scénarios requis.

## Lot 51 — mutualisation de l’année scolaire des suggestions

Recette lot 50 (frontend 47462755043, backend 58f8f17) : 20 E2E,
2100/2100 HTTP, 60/60 contrôles health. P95 groupés en ms : matricule
123,78 ; faute 145,18 ; préfixe 134,63 ; classe 100,75 ; toutes catégories
370,24 ; mixte 389,54 ; suggestions 374,75. Quatre scénarios sur sept
respectent la cible sur les trois séries. Les pics hors handler restent
importants ; ces percentiles marginaux ne démontrent pas une cause.

Les trois compteurs liés à l’année partageaient la même lecture de l’année
courante unique. Quand au moins deux compteurs sont autorisés, le routeur
résout l’année une fois dans la même session et transmet son ID aux compteurs
autorisés. Au maximum deux lectures redondantes évitées ; aucun cache partagé,
aucun changement de cohorte, permissions ou contrat. Une année absente ou
ambiguë laisse les compteurs concernés à null ; les absences restent
indépendantes. Les appels unitaires conservent leur comportement. Phase de
mesure academic_year distincte en test. Gain HTTP à mesurer.

## Lot 54 — classes dans le lot de fournisseurs stricts

Lot 53 : 21 E2E et 2100/2100 HTTP, P95 globaux 75,43 / 85,64 / 241,57 /
57,99 / 301,55 / 310,30 / 90,91 ms (47466200914), 4/7 stables. Le chemin
mixte dépassait 200 ms à chaque passage, malgré des médianes faibles.
Le lot de fournisseurs chiffrés inclut maintenant la branche classe si
elle est demandée et autorisée. La classe garde son LIMIT 4 et son ordre SQL
exact/alias/préfixe, avec un ordinal calculé sur les quatre lignes bornées.
Une lecture SQL au lieu de deux pour ce chemin ; aucune concurrence de session,
aucun cache, aucune modification des permissions ou des limites. Les recherches
classe seule et non chiffrées restent inchangées. Tests MySQL d’équivalence,
ordre et limite, et tests d’autorisation. Gain HTTP à mesurer sur la même recette.

## Lot 55 — fondation du flag tenant

Migration 0094 : booléen spotlight_remote_enabled dans school_settings,
désactivé par défaut, upgrade/downgrade idempotents. GET /auth/me/spotlight
lit uniquement la base de la session authentifiée et renvoie un booléen
sans cache HTTP ; singleton absent ou ambigu => false. Le réglage est exclu
des compositors PDF et n'est pas ajouté aux payloads de modification scolaires.
Tests du contrat et de la lecture restrictive. Ce lot n'active aucun tenant :
la commande d'administration auditée, le contrôle serveur des fournisseurs et
le raccordement frontend restent nécessaires avant le pilote. Ne pas interpréter
le nouveau champ comme un mécanisme de blocage opérationnel à ce stade.

## Lot 61 — mesure des dépendances avant handler

Ajout de deux durées numériques `auth` et `tenant_gate` sur la réponse Server-Timing des recherches/suggestions admin, uniquement APP_ENV=test et opt-in. Durées stockées sur l'objet TokenData de la requête, pas de cache global ni de donnée d'identité dans l'en-tête. `auth` inclut validation et lecture d'identité (et éventuelle acquisition de connexion à ce stade) ; `tenant_gate` inclut lecture fraîche du flag. Les deux sont distincts de `handler`, pas de changement de permissions ni de requêtes. Le reste hors handler demeure composite ; percentiles non additifs.

## Lot 66 — décomposition du coût du lot de fournisseurs

Run 47566936656 : 300/300 requêtes concurrentes multi-tenant, P95 77,85 ms
sur petites fixtures ; le P95 mixte avec 20k élèves reste 324,29 ms baseline
et 377,19 ms candidat. Ajouter trois sous-phases test-only au lot strict :
construction de la requête SQL, execute + récupération des lignes (inclut
compilation, attente/driver et SQL ; pas une mesure serveur MySQL pure),
classement/projection. La phase globale directories et le handler restent
comparables ; ces sous-phases sont imbriquées, ne pas les additionner au
handler ni aux résidus. Aucun changement de filtre, requête SQL, pool,
authentification ou classement. Nouveau benchmark nécessaire pour identifier
une optimisation justifiée.

## Lot 67 — acquisition de connexion et identité JWT

Run 47572905769, pool baseline : P95 mixte 254,30 ms, auth 177,89 ms,
construction SQL 3,99 ms, execute/fetch 29,13 ms, classement 0,11 ms.
Candidat : mixte 270,84 ms, auth 59,97 ms ; 2/7 scénarios stables pour
chaque profil. Les percentiles marginaux ne démontrent pas une cause.
En mode test opt-in seulement, après validation du JWT et du tenant, la
session acquiert explicitement sa connexion avant le SELECT d'identité.
Mesures imbriquées auth_checkout (attente, création/pre-ping éventuels,
ordonnancement) et auth_identity (projection et exécution). Même transaction,
aucune nouvelle lecture, aucun cache, aucun changement PAT ou production.
Le benchmark isole aussi les phases des 5 % de requêtes HTTP les plus lentes
par scénario et passage. Pas de soustraction de P95 ni de preuve d'un gain.

## Lot 68 — expérimentation multi-processus

Run 47577830559 : 4/7 scénarios stables pour les deux pools. Le mixte
baseline 271,57 ms et candidat 254,04 ms reste instable. Dans les 15 requêtes
mixtes les plus lentes du candidat, checkout P95 21,03 ms, identité 193,49 ms,
flag 171,12 ms, RBAC 160,83 ms et SQL fournisseurs 12,28 ms. Ces pics se
répartissent entre requêtes et phases ; ni saturation du pool ni ordonnanceur
ne sont démontrés comme cause unique. Comparer 1 processus 20+10 à 2 processus
10+5 chacun, même plafond nominal agrégé par tenant (30), avec une troisième
recette CI à 20k/20 clients. En-tête X-Spotlight-Worker uniquement dans le
mode test opt-in pour compter les processus réellement sollicités ; le rapport
ne conserve que les effectifs anonymisés. Aucun changement de déploiement réel.

## Lot 70 — classes, matricules partiels, homonymes et totaux

Subtitre élève : « classe · matricule ». La classe vient de l'inscription en
vigueur, selon la règle de `enrollment_in_force` : refus et annulations exclus,
année courante d'abord, puis la plus récente déjà commencée. Scalaire corrélé,
une valeur par élève, aucune jointure qui duplique un élève. Homonymes : à
score égal, l'élève dont l'inscription en vigueur est de l'année courante passe
avant les autres (même sous-requête corrélée, dans ORDER BY et dans le
classement Python), puis le nom. Le total par type renvoyé est un COUNT borné
à 1 000 lignes sur le même prédicat que le fournisseur, en un seul UNION ALL
(un aller-retour SQL). Une valeur égale à 1 000 signifie « 1 000 ou plus ».
Pour une recherche floue, le total ne descend jamais sous le nombre renvoyé.

Matricule partiel : à partir de trois chiffres seulement. Le préfixe utilise
l'index unique de `enrollment_number`. Le suffixe (`LIKE '%fragment'`) ne peut
pas utiliser un index B-tree : c'est un parcours non borné des élèves non
archivés. LIMIT borne les lignes renvoyées, pas les lignes lues ; aucun coût
n'est mesuré. Deux chiffres restent exacts. Score 96, sous le matricule
exact (110), au-dessus d'un simple préfixe de nom (95).

Classes : « 6 A » et « 6A » se développent comme « 6e A » et « 6ème A », sans
toucher aux autres niveaux (2nde, 1re, Tle restent explicites). Le même module
sert la recherche des classes du portail enseignant.

Téléphone parent : correspondance sur les chiffres seulement, à partir de huit
chiffres, et seulement pour un appelant qui a `admin:parents:read`. Le téléphone
n'est jamais renvoyé. Le test porte sur une table `parents` non indexée
(séparateurs retirés en SQL, puis LIKE avec jokers des deux côtés) : un parcours.

Non mesuré : plans EXPLAIN MySQL de ces trois chemins (suffixe matricule,
téléphone, prédicat de totaux), latence p95 sur données réelles. Ne pas
déclarer d'objectif atteint sans recette.

