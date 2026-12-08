---
paths:
  - "app/services/payments/**/*.py"
  - "app/services/funding_policy.py"
  - "app/services/enrollment_closure*.py"
---

# Règle : trop-perçu

Un trop-perçu est un enregistrement de compensation. Ce n'est jamais un statut de versement.

- Trois politiques : `refuser` (défaut, comportement actuel), `rembourser_financeur`, `garder_eleve`. Seule `refuser` s'enregistre pour l'instant ; les deux autres répondent « Disponible prochainement ».
- L'argent d'un financeur ne quitte jamais le tiroir de caisse. Il repart par virement ou par chèque.
- L'argent gardé pour l'élève ne sert que par un acte explicite. Il n'expire jamais et suit l'élève.
- Un remboursement est demandé par une personne et approuvé par une autre. Une fois exécuté, il est immuable.
- Un remboursement en espèces à une famille sort du tiroir du jour où il est fait.
- `refunded` n'est jamais posé sur un versement. Le statut ne dit pas ce qui a été rendu.
- Changer la politique ne modifie aucun trop-perçu existant.
- Montants : francs entiers, `Decimal` uniquement, jamais de `float`.
- Ordre des verrous : réglage, élève, inscription, versement, trop-perçu, frais.

## Clôture d'une inscription

- Refuser ou annuler une inscription ouverte est interdit tant qu'un versement encaissé ou en attente lui est rattaché (`enrollment_closure.ensure_closable`).
- La garde verrouille la ligne de l'inscription avant de lire les versements. Une inscription déjà close n'est ni refusée ni corrigée.
- Une réimputation ne libère rien : l'argent reste sur le dossier. Il faut annuler les versements.
