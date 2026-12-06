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
