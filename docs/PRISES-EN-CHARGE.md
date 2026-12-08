# Prises en charge institutionnelles

Une prise en charge est un paiement fait à l'école par un tiers (mairie, ONG, entreprise, fondation) pour le compte d'un élève. Ce document décrit ce que le logiciel fait réellement. Il s'adresse à trois lecteurs : le guichet et la comptabilité (partie 1), la direction (partie 2), l'équipe technique (partie 3). Les libellés cités sont ceux de l'écran.

## 1. Au guichet et à la comptabilité

### Avant de commencer

La fonction est désactivée par défaut. Tant que la direction ne l'a pas activée, le moyen « Prise en charge » n'apparaît pas dans le formulaire d'encaissement. Il faut aussi qu'un organisme soit actif dans le catalogue, et que votre profil ait le droit de saisir ce moyen (voir la partie 2).

### Enregistrer une prise en charge

1. Ouvrez l'encaissement de l'inscription de l'élève (fenêtre « Encaisser un versement »).
2. Dans « Mode de paiement », choisissez « Prise en charge ».
3. Dans « Organisme financeur », choisissez l'organisme. Seuls les organismes et catégories actifs sont proposés. Le champ de recherche s'appelle « Rechercher un financeur ».
4. Renseignez la « Référence justificative ». Elle est obligatoire, de 1 à 100 caractères : c'est la référence du règlement confirmé par le financeur.
5. Saisissez le montant. Les « Notes » sont facultatives et restent internes.
6. Enregistrez le versement.

Le montant ne peut pas dépasser la dette restante de l'inscription, calculée sur les seuls versements encaissés. L'imputation suit les mêmes règles qu'un versement ordinaire : cascade par priorité, ou montants nommés par frais si vous les saisissez.

### Ce que « en attente » veut dire

Quand la validation est obligatoire (réglage par défaut), une prise en charge enregistrée est « en attente » :

- le versement et sa répartition sont écrits, mais le solde de l'inscription ne baisse pas ;
- le reçu n'est pas délivrable : le logiciel répond « La prise en charge doit être validée avant émission du reçu » ;
- la validation de l'inscription n'est pas proposée ;
- le versement n'entre dans aucun total de caisse ni de journal, puisque seuls les versements encaissés comptent.

Une attente ne réserve pas le reste à payer. Si deux prises en charge en attente visent le même reste, la première validée passe. La suivante est refusée à sa validation, parce que sa répartition ne tient plus : il faut la rejeter et la ressaisir.

### Valider

Valider exige le droit « funding:validate » (par défaut : admin et directeur). Sur la ligne du versement, l'icône « Valider le versement » suivie du nom de l'élève ouvre la fenêtre « Valider cette prise en charge ? ». Saisissez le « Motif de la décision » : une phrase, au moins 10 caractères une fois les espaces en trop retirés, 500 au plus. Puis confirmez par « Valider ».

Après validation, le versement est encaissé, le solde baisse et le reçu peut être délivré.

### Rejeter

Rejeter une prise en charge en attente demande le même droit que la valider. Le bouton s'appelle « Rejeter » (« Rejeter le versement » suivi du nom de l'élève). La fenêtre « Rejeter cette prise en charge ? » demande le même motif, et la confirmation s'appelle « Rejeter ».

Le versement reste dans le journal, marqué annulé, sans trace de validation. Il est compté dans « Rejeté » au bilan.

Le caissier qui a saisi la prise en charge ne voit ni « Valider » ni « Rejeter » tant qu'il n'a pas ce droit de contrôle. Le serveur refuse d'ailleurs d'annuler une prise en charge en attente à quiconque ne l'a pas.

### Corriger une prise en charge validée

Une prise en charge validée ne se corrige pas comme un encaissement ordinaire :

- **Annuler** : bouton « Annuler » sur la ligne, motif obligatoire. Le versement reste dans le journal, marqué annulé. Il est compté dans « Annulé » au bilan.
- **Réimputer** : bouton « Réimputer » dans l'historique des paiements de l'inscription. Il déplace un montant d'un frais vers un autre frais du même dossier. Le montant, la date, le moyen et le caissier ne changent pas. La fenêtre s'intitule « Déplacer cette imputation ? » ; elle demande « Vers quel frais », « Combien », « Pourquoi », puis se confirme par « Déplacer ce montant ».

Pour ces deux gestes, il faut le droit de contrôle (« funding:validate »). Cela vaut même pour le caissier qui a saisi la prise en charge, et même pour quelqu'un qui a le droit « annuler tout » (« payments:cancel:any »). Le bouton peut s'afficher à un caissier : le serveur refuse alors l'opération.

Si la direction a désactivé la validation, la prise en charge n'a jamais été contrôlée. La règle caissier s'applique alors : on ne corrige que sa propre saisie, et seulement tant que la journée de caisse n'est pas clôturée.

### Reçus

Le reçu d'une prise en charge validée s'imprime comme celui de tout versement, avec une ligne « Financeur » portant le nom de l'organisme. Le reçu d'une prise en charge en attente est refusé.

### Bilan par organisme

Dans Paiements, le bouton « Prises en charge » (« Financeurs » sur téléphone) apparaît dès qu'il existe une prise en charge sur la période affichée. Il ouvre un volet ; cliquer sur un organisme filtre la liste sur ses versements. Elle suit les filtres du journal : période, caissier, classe, élève, statut, etc. Elle est cloisonnée comme la liste : un caissier voit « Vos versements uniquement ».

Montants affichés pour chaque organisme :

- **Organisme** : le nom actuel de l'organisme, avec sa catégorie (mairie, ONG, etc.) en petit. Si l'organisme n'est plus identifiable, le nom figé sur le versement est affiché, puis « Financeur non renseigné ».
- **Versements** : le nombre de versements distincts.
- **Enregistré** : la somme des quatre états ci-dessous.
- **En attente** : pas encore validé.
- **Validé** : encaissé. C'est la seule colonne qui est acquise.
- **Rejeté** : annulé sans aucune trace de validation, c'est-à-dire refusé par le contrôleur.
- **Annulé** : validé, puis annulé ensuite.

Le total reste visible en bas du volet.

**Limite connue.** Une prise en charge encaissée sans validation (la direction a coupé le contrôle), puis annulée plus tard, tombe dans « Rejeté ». Elle était pourtant validée, et rien dans les données ne garde ce passage.

### Filtre de catégorie

Le filtre « Catégorie » du journal propose « Toutes catégories » ou une catégorie de frais. Il change le sens des totaux :

- **Bilan** : chaque montant ne compte que la part imputée sur cette catégorie. Exemple : un versement de 100 000 FCFA, dont 60 000 FCFA sur la scolarité, compte 60 000 FCFA avec le filtre « Scolarité ». Le nombre de versements reste un comptage distinct.
- **Liste et CSV** : ils gardent les versements entiers. Un versement qui touche la catégorie apparaît en entier, à son montant total. L'écran le rappelle quand le filtre est actif.

Le bouton « CSV » exporte les imputations détaillées. Le fichier contient **une ligne par catégorie imputée**, et non une ligne par versement. Chaque ligne reprend l'identifiant du versement, sa date, l'élève, le financeur, le moyen et le statut, puis donne la « Part imputée XOF » sur sa catégorie. Pour retrouver le total d'un versement, additionnez ses lignes sur le même identifiant. « Part validée XOF » ne vaut le montant que pour un versement encaissé, zéro sinon. Au-delà de 5 000 versements, l'export est refusé : il faut resserrer les filtres.

## 2. Pour la direction

### Activer la fonction

Allez dans Paramètres, onglet « Validation des prises en charge », et activez « Activer les prises en charge ». Il faut le droit « funding:policy:update » (admin et directeur par défaut).

Désactivée, la fonction refuse toute nouvelle saisie, même par un profil autorisé, avec le message « Les prises en charge ne sont pas activées. » Les prises en charge déjà saisies restent dans l'historique, et celles qui sont en attente se valident ou se rejettent toujours.

Ordre conseillé pour une mise en service :

1. Activer la fonction.
2. Dans Paramètres, onglet « Moyens de paiement », cocher « Prise en charge » pour les profils qui doivent la saisir. Cet écran ne liste que les profils qui peuvent déjà encaisser (droit « payments:create »). Il demande le droit « admin:roles:write ».
3. Créer le catalogue : organismes et catégories.
4. Donner le droit « funding:validate » aux contrôleurs, dans « Rôles & permissions ».

### Politique de validation

- **« Validation obligatoire (Maker-Checker) »** : activée par défaut. Une prise en charge reste en attente jusqu'à la décision d'un contrôleur. Si la direction la désactive, chaque prise en charge est encaissée tout de suite : le solde baisse sans contrôle, et les corrections suivent la règle caissier. C'est une décision lourde, à réserver à un établissement qui contrôle ces montants autrement.
- **« Dérogation d'auto-validation »** : désactivée par défaut, et réservée aux personnes qui ont aussi le droit « funding:validate:self ». Elle permet à un contrôleur de valider, ou de corriger, une prise en charge qu'il a saisie lui-même. Le logiciel refuse cette dérogation si la validation obligatoire est coupée. Une validation faite sous dérogation est signalée dans le journal d'audit.

Chaque changement de politique est journalisé.

### Catalogue

Paramètres, onglet « Organismes financeurs » (droit « funding:read »). Deux sous-onglets : « Organismes » et « Catégories ».

- Créer : « Nouvel organisme » ou « Nouvelle catégorie » (droit « funding:create »).
- Modifier : « Modifier » (droit « funding:update »).
- Archiver ou réactiver : « Archiver » ou « Réactiver », après confirmation (droit « funding:archive »).
- Consulter : « Consulter », sans droit d'écriture.

Règles :

- Le « Code stable » se choisit à la création : minuscules, chiffres, tiret ou tiret bas, 64 caractères au plus. Il ne se modifie plus ensuite.
- Une catégorie se renomme, et rien d'autre.
- Un organisme porte un nom, un code, une catégorie, un responsable, un téléphone, un e-mail, une adresse et des observations (4 000 caractères au plus). Le guichet ne voit que le nom et la catégorie : coordonnées et observations restent privées.
- Une catégorie archivée masque ses organismes au guichet. On ne peut ni créer un organisme dans une catégorie archivée, ni le déplacer vers elle, ni le réactiver tant qu'elle est archivée.
- Archiver un organisme le retire du guichet et des nouvelles saisies. Il reste dans l'historique, dans les bilans et dans le filtre du journal.
- Rien ne se supprime : le catalogue n'a pas de suppression.

### Qui reçoit quel droit

| Droit | Ce qu'il permet | Par défaut sur un établissement neuf |
|---|---|---|
| `payments:create` | Encaisser, ordinaire ou prise en charge | Profils de caisse |
| `payments:method:institutional_funding` | Saisir une prise en charge | Personne : à cocher dans « Moyens de paiement » |
| `funding:validate` | Valider, rejeter, corriger une prise en charge validée | Admin, directeur |
| `funding:validate:self` | Valider ou corriger sa propre saisie, si la dérogation est ouverte | Personne |
| `funding:policy:read`, `funding:policy:update` | Voir, modifier l'activation et la validation | Admin, directeur |
| `funding:read` | Voir le catalogue | Admin, directeur |
| `funding:create`, `funding:update`, `funding:archive` | Créer, modifier, archiver organismes et catégories | Admin, directeur |
| `payments:cancel:any` | Annuler ou réimputer un encaissement ordinaire d'un autre caissier | Selon le profil (sans effet sur une prise en charge validée) |

Le logiciel ne nomme aucun rôle en dur : seule compte la matrice des droits. Sur un établissement existant, les droits du catalogue et de la politique sont donnés aux rôles admin et directeur par la migration, les autres profils doivent les recevoir à la main.

Conseils, sans effet technique :

- Le caissier reçoit « payments:create », et « payments:method:institutional_funding » s'il saisit les prises en charge.
- Le contrôle (« funding:validate ») revient à une personne distincte du caissier, par exemple le comptable ou le directeur.
- Ne donnez « funding:validate:self » que si le besoin est réel : c'est ce droit qui permet à quelqu'un de valider sa propre saisie.

## 3. Technique

### Tables et migrations

**0096_funding_catalog** (`alembic/versions/20261207_0096_funding_catalog.py`) :
- crée `funding_categories` (code unique, nom, actif) et `funding_organizations` (code unique, nom, `category_id` en RESTRICT, coordonnées, notes, actif) ;
- crée les droits `funding:read`, `funding:create`, `funding:update`, `funding:archive`, accordés aux rôles admin et director.
- Downgrade : refusé si une des deux tables contient une ligne.

**0097_funding_policy** (`alembic/versions/20261207_0097_funding_policy.py`) :
- `school_settings` : `funding_enabled` (faux), `funding_validation_required` (vrai), `funding_allow_self_validation` (faux) ;
- `payments.method` : l'ENUM reçoit `institutional_funding` (et conserve `mobile_money`) ;
- `payments` : `funding_request_hash` (64), `funding_validation_reason` (500), `funding_organization_id` (FK RESTRICT, indexée), `funding_organization_name` (255), `funding_category_name` (150), `funding_validated_by` (sans clé étrangère), `funding_validated_at` ;
- droits `funding:policy:read`, `funding:policy:update`, `funding:validate` (admin, director) ; `funding:validate:self` et `payments:method:institutional_funding` ne sont accordés à personne.
- Downgrade : refusé s'il existe un versement avec `funding_organization_id` renseigné ou `method = 'institutional_funding'`.

Modèles : `app/models/funding.py`. Constantes des moyens : `app/core/payment_methods.py`.

### Services principaux

- `app/services/funding_policy.py` : lecture et écriture du réglage (verrou), contrôle du validateur (`ensure_checker`).
- `app/services/funding_catalog.py` : créations, modifications et statuts du catalogue, avec audit.
- `app/services/payments/institutional.py` : contrôles d'un encaissement par prise en charge (`load_context`), empreinte de la demande (`request_hash`).
- `app/services/payments/recording.py` : `record_enrollment_payment`, `_ecrire_versement`.
- `app/services/payments/lifecycle.py` : `validate_payment`, `cancel_payment` (le rejet est une annulation faite par un `funding_actor`).
- `app/services/payments/_correction.py` : `ensure_may_correct` (règle de correction), `motif_valide`.
- `app/services/payments/reallocation.py` : `reallocate_payment`.
- `app/services/payments/_replay.py` : `versement_deja_ecrit` (idempotence).
- `app/services/payments/methods.py` : `ensure_method_allowed`, `allowed_methods_for`.
- `app/services/payments/funding_summary.py` : bilan par organisme.
- `app/services/payment_method_settings.py` : matrice « Moyens de paiement ».
- `app/repositories/payment_filters.py` : filtres communs, `montant_du_perimetre` (part de catégorie).
- `app/services/payments_journal_service.py`, `app/services/exports/payments_journal_csv.py` : journal et CSV.

### Endpoints

| Méthode et chemin | Droit | Rôle |
|---|---|---|
| GET `/admin/funding/categories`, `/admin/funding/organizations` | `funding:read` | Liste paginée, filtres `q`, `active`, `category_id` |
| POST `/admin/funding/categories`, `/admin/funding/organizations` | `funding:create` | Création (201) |
| PUT `/admin/funding/categories/{id}`, `/admin/funding/organizations/{id}` | `funding:update` | Modification (catégorie : nom seul) |
| PATCH `/admin/funding/{categories,organizations}/{id}/status` | `funding:archive` | Archiver ou réactiver |
| GET, PUT `/admin/funding/policy` | `funding:policy:read`, `funding:policy:update` | Les trois réglages |
| GET, PUT `/admin/payment-methods` | `admin:roles:read`, `admin:roles:write` | Moyens par profil |
| GET `/payments/funding-organizations` | `payments:create` | Organismes actifs pour le guichet |
| GET `/payments/journal-funding-organizations` | `payments:read` | Organismes ayant un versement visible, archivés compris |
| POST `/enrollments/{id}/payments` | `payments:create` | Encaissement ; prise en charge si `method = institutional_funding` |
| POST `/enrollments/{id}/payments/preview` | `payments:read` | Aperçu d'imputation, sans écriture |
| POST `/payments/{id}/funding-validate` | `funding:validate` | Valider (motif) |
| POST `/payments/{id}/funding-reject` | `funding:validate` | Rejeter (motif) |
| POST `/payments/{id}/validate` | `payments:create` | Refusé pour une prise en charge |
| POST `/payments/{id}/cancel` | `payments:create` + règle de correction | Annuler |
| POST `/payments/{id}/reallocate` | `payments:create` + règle de correction | Réimputer |
| GET `/payments/funding-summary` | `payments:read` | Bilan par organisme (`fee_category_id` pour la part) |
| GET `/payments/{id}/receipt` | `payments:read` | Reçu PDF |

### Invariants

1. **Une attente ne réduit jamais la dette.** Toutes les sommes de dette lisent les seuls versements `completed` (`completed_amounts_for_locked_fees`, `paid_by_enrollment`, `remaining_cash`). À l'enregistrement, les statuts des frais ne sont recalculés que si le versement n'est pas en attente.
2. **La somme des imputations vaut le montant du versement.** Vérifiée avant la première écriture, puis après chaque réimputation.
3. **Une annulation garde ses imputations** mais sort de tous les totaux. Tout lecteur d'imputations doit joindre `payments` et filtrer `status = 'completed'`.
4. **Règle de correction.** Une prise en charge validée ne se corrige que par un `funding:validate` (`ensure_checker`). Le droit « annuler tout » ne contourne pas ce contrôle. L'auto-validation exige à la fois la dérogation de la politique et `funding:validate:self`. Un créateur non identifiable est refusé.
5. **Motif.** Minimum 10 caractères après réduction des espaces, maximum 500 en base.
6. **Une seule validation.** Une seconde validation d'un versement déjà `completed` renvoie 409 (machine d'états `VALID_TRANSITIONS`).
7. **Idempotence.** Clé de 8 à 64 caractères, obligatoire pour une prise en charge, unique en base. Un renvoi rend le versement déjà écrit. Une clé déjà utilisée pour une autre inscription ou un autre montant est refusée. Pour une prise en charge, le renvoi doit venir du même utilisateur, avec la même empreinte de demande.
8. **Montant institutionnel.** Au plus deux décimales, plafond de 9 999 999 999 999,99.
9. **Bilan.** Les quatre états doivent additionner exactement `total_recorded`. Un état inconnu fait échouer le bilan (erreur journalisée), au lieu de disparaître.

### Ordre des verrous

Ordre effectivement pratiqué :

- **Enregistrer une prise en charge** : réglage (verrou partagé) puis organisme, catégorie, inscription, frais.
- **Enregistrer un versement ordinaire** : inscription, puis frais.
- **Valider, rejeter, annuler, réimputer** : inscription, versement, réglage (verrou partagé, si contrôle), frais. La réimputation verrouille les deux frais dans l'ordre de leurs identifiants.
- **Modifier le réglage** : réglage seul, en verrou exclusif.

**Écart à traiter.** Le commentaire de `ensure_may_correct` dit que le réglage est pris « dans le même ordre que la validation ». À l'enregistrement, il est pris avant l'inscription. Un interblocage est donc possible en théorie avec une modification du réglage en cours : InnoDB annule alors une des transactions, sans écriture partielle. Ce cas n'est pas couvert par les tests. Il faut soit prendre le réglage après l'inscription à l'enregistrement, soit corriger le commentaire.

### Tests

- Services (sans base) : `tests/services/test_funding_policy.py`, `test_funding_correction_guard.py`, `test_funding_summary.py`, `test_cash_pending_funding.py`, `test_institutional_payment.py`, `test_fee_statement_funding.py`.
- Routes : `tests/routers/test_funding_catalog.py`, `tests/routers/test_funding_summary_route.py`.
- CSV : `tests/test_funding_journal_csv.py`.
- MySQL réel : `tests/test_institutional_funding_mysql.py` (cycle complet, réimputation, deux contrôleurs en concurrence) et `tests/test_funding_catalog_mysql.py`. Ces tests refusent de tourner si le nom de la base ne se termine pas par `_test`.

### Retour arrière

- **Retour de l'application** à la version précédente : le schéma reste en place. Les colonnes ajoutées sont nulles ou ont une valeur par défaut, et l'ancien code les ignore. Pour couper la fonction sans toucher au schéma, désactivez `funding_enabled` dans la politique : les nouvelles saisies sont refusées, les attentes restent à traiter.
- **Downgrade 0097** : refusé s'il existe des versements institutionnels. Sinon, il retire colonnes, droits et valeur de l'ENUM.
- **Downgrade 0096** : refusé si le catalogue contient des lignes. Il s'exécute après le downgrade de 0097.

### Limites connues

- **Pas de remboursement ni d'avoir.** Une correction est une annulation ou une réimputation. Aucun argent n'est rendu, et la valeur `refunded` (affichée par l'écran) n'est jamais posée.
- **Annulation après validation désactivée** : une prise en charge encaissée sans validation puis annulée est comptée « Rejeté » (voir la partie 1).
- **Pas de clé d'idempotence sur la réimputation.** Un renvoi après une coupure réimpute une seconde fois, dans la limite du reste dû.
- **Deux attentes sur le même reste.** Une attente ne réserve rien : la seconde validation est refusée à la fin (voir la partie 1).
- **Application mobile.** Les portails élève et parent affichent le nom du financeur, en lecture seule. L'enregistrement n'existe que sur le guichet (`POST /enrollments/{id}/payments`).
- **Écart de verrous** décrit ci-dessus.
