# Finance 360 : audit et feuille de route

Audit du 2026-12-08, sur `develop` (backend `22e691e`, frontend `aa3aceb`) et sur
KLASSCIv2 (`presentation`, `16e02d81f`). Lecture de code : rien ici ne prouve ce
qui tourne en production. « Absent » vient de recherches par mots-clés.

## Ce qui existe

| Domaine | College | KLASSCIv2 | Suite |
|---|---|---|---|
| Encaissement, imputation, correction | Présent | Présent | Consolider |
| Sessions de caisse, écarts | Présent | Non étudié | Consolider |
| Tranches et accords individuels | Présent | Présent | Retard corrigé avec la balance âgée |
| Prises en charge | Présent, validation distincte | Non étudié | Créance sur l'organisme à créer |
| Dettes d'une année passée | Présent à la réinscription | Présent | À réunir dans le recouvrement |
| Balance âgée | Livrée avec ce document | Partielle | Vue par famille, par organisme |
| Relances planifiées | Livrées (#613) | Présent, fragile | Retour de livraison MailPulse |
| Promesses de paiement | Livrées (#608) | Non étudié | Suivi par organisme |
| File d'envoi durable | Relances seulement (#613) | Non étudié | Versements, absences, notes (#537) |
| Dépenses, fournisseurs, budgets | Absent | Absent | Lot dépenses |
| Comptes de trésorerie, rapprochement bancaire | Absent | Non étudié | Lot dépenses |
| Paie | Absent | Présent, règles à valider | Validation externe d'abord |
| Partie double, états financiers | Absent | Non étudié | Validation externe d'abord |
| Prévisions | Absent | Présent, non évalué | Après la trésorerie |

## À ne pas reprendre de KLASSCIv2

- Des poids et des seuils de risque fixés à la main, jamais comparés aux impayés réels.
- Un intervalle « à 95 % » tiré de la dispersion des montants, pas de l'erreur de prévision.
- Une relance dite efficace dès qu'un paiement quelconque suit dans les 30 jours.
- Une relance en échec qui fait quand même monter le niveau d'escalade.

À reprendre : une seule définition de la population pour la liste, les compteurs
et l'envoi, et une nouvelle vérification au moment d'envoyer.

## Règles de la balance âgée

- L'ancienneté part de l'échéance de la famille : son accord, sinon la grille de
  l'école. Une échéance du jour est exigible.
- Les versements soldent l'échéance la plus ancienne d'abord.
- `échu + non échu + sans échéance = reste à payer`, pour chaque élève et au total.
- Le total échu est le retard du suivi des échéanciers : même chargement, même règle.
- Tranches par défaut : 30, 60, 90 et 180 jours. L'API en accepte d'autres (`bounds=15,45`).

Limites :

- Frais obligatoires seulement, une année scolaire à la fois.
- Pas d'état à une date passée : ni la grille ni les frais ne sont historisés.
- Une prise en charge validée compte comme réglée, même si l'organisme n'a pas encore viré.
- 5 000 inscriptions au plus par consultation, avec une erreur explicite au-delà.

## Règles du recouvrement

- Une promesse ne change aucun solde. Elle est tenue si la somme entre avant sa date ;
  une prise en charge compte au jour de sa validation.
- Une seule promesse en cours par élève. Une promesse échue reste au dossier.
- Une contestation ouverte sort la famille de la liste à contacter.
- Une famille à jour cette année mais débitrice d'une année passée apparaît en
  choisissant cette année-là.

## Règles des relances

- Rien ne part sans un clic. L'envoi automatique existe, désactivé par défaut : une
  préparation par jour, sur l'année en cours.
- Écartés : contestation, promesse ou rappel en cours, versement en attente, retard
  trop récent ou trop faible, relance de moins de 7 jours (réglable).
- Tout est revérifié juste avant l'envoi. Le montant annoncé est celui du moment.
- Une reprise garde la même clé et le même texte ; si le montant a changé, elle est abandonnée.
- Trois reprises (10 minutes, 1 heure, 6 heures), puis échec affiché.
- Une fiche parent reliée à plus de 13 élèves n'est pas une famille : elle ne reçoit rien.
- L'adresse et le texte sont effacés une fois le message traité.
- « Transmise » veut dire acceptée par MailPulse, pas lue par la famille.
- Les interrupteurs MailPulse de l'école s'appliquent tous.

## Réglementation : à faire valider

Les sites officiels ivoiriens n'ont presque rien livré. **Rien de ce qui suit ne
doit devenir une règle de calcul sans la validation d'un expert-comptable.**

| Sujet | Trouvé | Niveau |
|---|---|---|
| Référentiel | AUDCIF pour une société ; SYCEBNL depuis le 1er janvier 2024 pour les associations. Dépend du statut de chaque école | Secondaire |
| Seuils du système minimal de trésorerie | 60, 40 ou 30 millions de FCFA selon l'activité | Secondaire, faible |
| Conservation des pièces | Non trouvé | À demander |
| Facture normalisée (FNE) | Généralisée en 2025. Cas de l'enseignement privé non établi | À demander à la DGI |
| TVA sur la scolarité | Exonération citée par un guide ancien, non confirmée pour 2026 | À demander |
| CNPS | Retraite 14 % (7,7 + 6,3) ; autres branches contradictoires | Secondaire |
| Impayés et données de mineurs | Loi 2013-450 ; rien de précis trouvé | À demander à l'ARTCI |

Sources : [SYCEBNL](https://www.ohada.com/actualite/6569/acte-uniforme-relatif-au-systeme-comptable-des-entites-a-but-non-lucratif-sycebnl.html),
[CNPS, Cleiss](https://www.cleiss.fr/docs/cotisations/cotedivoire.html),
[balance âgée, ERPNext](https://docs.frappe.io/erpnext/user/manual/en/accounts/accounts-receivable).

## Ordre proposé

1. **Recouvrement** (livré, #608) : dossier par famille, contacts, promesses, dettes de toutes les années.
2. **Relances** (livré, #613).
3. **Dépenses et trésorerie** : fournisseurs, approbation, comptes, rapprochement.
4. **Prévisions** : encaissements d'abord, comparés à une méthode naïve.
5. **Comptabilité générale et paie** : après validation du référentiel par un expert-comptable.
