# Spotlight — recette de pertinence et performance

Sur une base MySQL de test migrée (nom se terminant par _test) :

```bash
RUN_MYSQL_TESTS=1 pytest -s -q tests/test_spotlight_mysql.py
pytest -q tests/test_spotlight_search.py tests/test_spotlight_ranking.py
```

Le test MySQL insère 1 000 dossiers synthétiques dans une transaction annulée
et effectue 20 recherches par scénario, puis EXPLAIN sur le chemin matricule
et les candidats approximatifs. Aucun nom réel. Les mesures concernent la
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

Recette restante : 5 000 et 20 000 élèves, noms fréquents, accents, homonymes,
matricules, catégories séparées et combinées, 20 utilisateurs concurrents,
p95 HTTP, isolation réelle entre deux bases, vérification des logs et traces.

Pour les intentions de classe, POST /admin/search accepte désormais types: ["class"].
Les autres fournisseurs ne sont pas interrogés. Sans types, les cinq fournisseurs
autorisés restent disponibles. Le filtre ne confère aucun droit.
