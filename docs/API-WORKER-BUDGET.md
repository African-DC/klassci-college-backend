# Budget des envois publics et processus API

Référence #578. Le sémaphore qui protège les corps multipart publics est
local à chaque processus ; le quota Redis par minute est partagé, mais
ne limite pas le nombre de transferts simultanés.

Le lanceur `python -m app.core.serve` (CMD Docker) lit `API_WORKERS` et
transmet ce même nombre à Uvicorn. Le middleware réserve 4 / API_WORKERS
places par processus. Seules les valeurs 1 (défaut, quatre places) et 2
(deux places chacune) sont supportées. Le sémaphore borné et la libération
dans finally empêchent d'augmenter le budget sur erreur de fermeture.
La limite de taille, la mise en attente et le quota Redis existants restent
inchangés ; Redis indisponible reste un refus 503.

**Périmètre : un seul conteneur API, sans chevauchement d'instances.**
Ce n'est pas un sémaphore distribué. Ne pas démarrer Uvicorn directement
avec --workers >1, ni répliquer le conteneur ou utiliser un redéploiement
avec chevauchement. Un processus saturé peut attendre même si l'autre
dispose d'une place : compromis volontaire pour préserver la limite totale.
Un verrou distribué avec bail expirant pendant un envoi lent ne garantit
pas le plafond strict ; il n'est pas introduit ici.

Pour la recette staging seulement : API_WORKERS=2, DB_POOL_SIZE=10,
DB_MAX_OVERFLOW=5, un conteneur, CMD de l'image sans override. Contrôler
les processus effectifs, l'absence de chevauchement, CPU/RSS, limites
MySQL et Redis, uploads lents/annulés/oversize, reprise et accès au volume
commun. Vérifier en particulier que quatre transferts peuvent être traités
au maximum et que les places sont récupérées après annulation. La CI unitaire
vérifie configuration et libération ; elle ne remplace pas cette recette
multi-processus réelle. En cas d'incident, revenir à API_WORKERS=1 et aux
paramètres de pool initiaux validés, après arrêt complet de l'ancien
conteneur. Ne pas changer les paramètres de production ni Dokploy raw dans
cette PR. Celery/beat conservent leurs commandes propres.

## Lot 73 — recette HTTP CI

Les CI #579 (47602683651) et #580 (47602842265) ont réussi 9/9 chacune,
respectivement 2315 et 2320 tests réussis (3 ignorés chacun). La rotation
concurrente sur Redis réel est passée. Les tests unitaires de libération
sur exception et annulation aussi. Ajouter une recette CI avec deux vrais
workers Uvicorn sur le même port, un middleware réel et Redis de test.
Six connexions HTTP persistantes, trois par PID observé, envoient chacune
un corps synthétique vers un handler bloqué sur une barrière locale.
Exiger six arrivées, exactement deux entrées par PID avant libération,
puis six réponses conformes après libération. L'application de test
n'est pas incluse dans l'image Docker. Ce n'est pas une recette de dépôt
métier, ni une preuve de capacité du VPS. Nouvelle CI à confirmer.

## Budget MySQL avant staging

Pour T tenants actifs, W processus et un pool par tenant/processus,
le plafond nominal API est T × W × (pool_size + max_overflow), limité
aux engines encore dans le registre (64 par processus). Les connexions
encore empruntées à des engines évincés et les autres services s'ajoutent.
Avec 2 × (10+5), T=1/5/10/20 donne 30/150/300/600 connexions nominales
API, non préallouées. La capacité persistante nominale est T × 20, soit
20/100/200/400, contre T × 10 dans le profil historique 1 × (10+20).
Cette différence interdit de déduire la capacité de production du seul P95.

Relever depuis staging, puis production en lecture seule et sans secrets :
- MySQL : SHOW VARIABLES LIKE 'max_connections' ; SHOW GLOBAL STATUS
  WHERE Variable_name IN ('Threads_connected','Threads_running',
  'Max_used_connections','Aborted_connects','Connections').
- Hôte et conteneurs : CPU disponible, quota CPU, RSS et limites RAM,
  disque libre pour les spools, nombre effectif de processus API.
  Relever au repos, sous charge habituelle et sous charge de recette ;
  inclure worker Celery, beat, MySQL, Redis et autres applications.
- Inventaire des tenants actifs et simultanément sollicités, connexions
  d'administration/migration et marge de secours. Ne jamais imprimer
  la configuration brute Dokploy ni les DSN.

Ne pas accepter un budget calculé sans mesures réelles. Tester la montée
en charge en staging, comparer avec le profil historique et fixer une
marge approuvée pour la capacité MySQL/RAM avant de changer la production.
