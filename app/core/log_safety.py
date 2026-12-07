"""Neutralise les valeurs écrites dans le journal (logs).

Une valeur saisie par un utilisateur (nom, adresse, motif, identifiant pris dans
une URL) peut contenir un saut de ligne : dans le fichier de logs, il fabrique
une fausse entrée. `log_safe` remplace ces sauts par leur forme échappée, pour
que chaque événement tienne sur une seule ligne.
"""


def log_safe(value: object) -> str:
    """Texte de `value`, sur une seule ligne, prêt à être passé à un logger."""
    return str(value).replace("\r\n", "\\r\\n").replace("\n", "\\n").replace("\r", "\\r")
