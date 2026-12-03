"""Le garde-fou anti-secret — une seule définition pour toute la mémoire.

Une mémoire se relit, se consolide, se versionne dans git et finit dans une sauvegarde. Un mot de
passe ou une clé d'API n'y a rien à faire : il y survivrait à sa propre rotation.

DEUX COMPORTEMENTS, selon la couche :
  · le REGISTRE refuse la note        — c'est un geste délibéré, on peut le refuser et le dire ;
  · le BRUT masque la valeur          — on ne peut pas refuser d'écrire la conversation, mais on
                                        remplace le secret par un marqueur : la phrase reste, la
                                        valeur disparaît.

CE QUI N'EST PAS FILTRÉ, VOLONTAIREMENT : les longues suites de chiffres. Un SIRET
(123 456 789 00012), un IBAN, un numéro de téléphone ou un montant doivent rester mémorisables.
"""
from __future__ import annotations

import re
from typing import Tuple

MARQUEUR = "[secret masqué]"

# Formes reconnaissables d'un secret. Le mot-clé « mot de passe » est accepté jusqu'à 40 caractères
# avant sa valeur : « Le mot de passe NAS : … » (défaut trouvé au test du 22/09, le mot « NAS »
# s'intercalait), ainsi que la forme « mon mdp est … ».
# 0.10.8 (03/12/2026, audit du 02/12) : « Le mot de passe NAS EST X » (« est » loin du mot-clé), le pluriel
# (« les mots de passe : », « passwords: »), la valeur à la ligne suivante, le CORPS d'une clé privée (seule la ligne
# BEGIN était masquée) et les liens qui portent une clé (« …#key=… », « ?token=… ») passaient en clair.
MOT_CLE = r"\b(?:mots? de passe|passwords?|passwd|mdp|passphrases?|codes? secrets?|codes? pin)\b"
CLE_PRIVEE = r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
PARAMETRE_DE_LIEN = (r"(?<=[?&#;])(?:key|token|access_token|refresh_token|api_?key|apikey|secret|client_secret|password|pwd|"
                     r"auth|sig|signature)=[^&#\s]{6,}")
RE_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|xox[bp]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|" + CLE_PRIVEE +
    r"|" + PARAMETRE_DE_LIEN +
    # La valeur court JUSQU'À LA FIN DE LA LIGNE, pas jusqu'au premier espace : une phrase de
    # passe (« correct horse battery staple ») ou un mot de passe à espace (« Ab12 cD!7 »)
    # fuyait sinon à partir de son deuxième mot. Défaut trouvé à la revue du 23/09/2026.
    # Masquer quelques mots de trop est l'échec sûr ; en laisser passer un ne l'est pas.
    r"|" + MOT_CLE + r"[^\n]{0,40}?(?:[:=][ \t]*(?:\n[ \t]*)?[^\s][^\n]*"
    r"|\b(?:est|sont|is|are)\b[ \t]*(?:\n[ \t]*)?\S{4,}[^\n]*))", re.I)
_SEP = re.compile(r"[:=][ \t]*(?:\n[ \t]*)?|\b(?:est|sont|is|are)\b[ \t]*(?:\n[ \t]*)?", re.I)


def contient_secret(texte: str) -> bool:
    return bool(RE_SECRET.search(texte or ""))


def masquer(texte: str) -> Tuple[str, int]:
    """Rend (texte masqué, nombre de masquages). Le mot-clé est conservé, la valeur disparaît.

    « Le mot de passe NAS : Ab12!cD »  →  « Le mot de passe NAS : [secret masqué] »
    « wifi : mdp : correct horse battery »  →  « wifi : mdp : [secret masqué] »  (tout le reste de la ligne)
    """
    if not texte:
        return texte, 0
    compteur = 0

    def _remplacer(m: re.Match) -> str:
        nonlocal compteur
        compteur += 1
        trouve = m.group(0)
        if trouve.startswith("-----BEGIN"):                  # la clé entière, corps compris
            return MARQUEUR
        if "=" in trouve and re.match(PARAMETRE_DE_LIEN, trouve, re.I):   # « key=… » d'un lien : on garde le nom
            return trouve[:trouve.index("=") + 1] + MARQUEUR
        # « mot-clé … : valeur » ou « mot-clé … est valeur » : on garde tout jusqu'au PREMIER séparateur après le
        # mot-clé (celui qu'a trouvé l'expression) ; la valeur, et le reste de la ligne, disparaissent.
        cle = re.match(MOT_CLE, trouve, re.I)
        sep = _SEP.search(trouve, cle.end() if cle else 0)
        if sep:
            return trouve[:sep.end()] + MARQUEUR
        return MARQUEUR

    return RE_SECRET.sub(_remplacer, texte), compteur
