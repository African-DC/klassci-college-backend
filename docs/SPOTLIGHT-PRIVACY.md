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
