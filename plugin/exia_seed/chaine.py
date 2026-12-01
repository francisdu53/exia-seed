"""La chaîne des pages (`pages/.chaine.jsonl`) : un registre d'intégrité en ajout seul, une ligne par écriture de pages,
reliée à la précédente par son empreinte.

0.10.5 (26/11/2026) — l'algorithme et le format de la seconde instance (commit `0a9a850` de la seconde instance), repris tels
quels pour que les deux lignes n'aient qu'une chaîne. Jusqu'à la 0.10.3, CHAQUE ligne notait TOUTES les pages et git
recopiait le fichier entier à chaque commit — une croissance au carré du nombre de passages (447 Mo bruts cumulés chez
Nexa ; 2 129 pages, 202 passages : 34 Mo de chaîne, 1,6 Go de git avant compactage). Désormais :
- une ligne = `{lot, ts, modifiees: {page: sha256}, retirees: [page], precedent, empreinte}`, avec
  `empreinte = sha256(json([precedent, modifiees, retirees], sort_keys))` : les pages qui DIFFÈRENT de l'état noté par
  la ligne précédente, quel que soit l'écrivain — rien ne peut être oublié ;
- l'état complet se retrouve en rejouant les lignes (`etat_chaine_pages`), qui vérifie chaque lien et chaque empreinte ;
  une ligne à l'ancienne (« pages » : l'état complet) vaut un état de départ — aucune chaîne existante n'est réécrite ;
- un cache `pages/.chaine-etat.json` (page → empreinte, mtime, taille), hors historique et reconstructible, évite de
  relire la chaîne et de rehacher les pages qui n'ont pas bougé ;
- la dernière empreinte est lue depuis la FIN du fichier.
Compatibilité : les lignes « changées » de la 0.10.4 (`complet: false`, installée quelques heures le 26/11) sont lues
aussi. Le bulletin vérifie la chaîne (`verifier`) : personne ne le faisait avant la 0.10.4."""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Tuple

try:
    from .util import ajouter_ligne_jsonl, ecrire_json, lire_json, sha256_fichier
except ImportError:                                    # chargé seul, hors paquet (outils/bulletin.py)
    from util import ajouter_ligne_jsonl, ecrire_json, lire_json, sha256_fichier

CACHE_CHAINE = ".chaine-etat.json"                     # le cache de la chaîne : hors historique, reconstructible


def _empreinte(contenu) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(contenu, sort_keys=True).encode()).hexdigest()


def _derniere_empreinte(chaine: Path) -> str:
    """La dernière empreinte de la chaîne, sans relire tout le fichier ("genese" s'il est vide ou absent)."""
    if not chaine.exists() or chaine.stat().st_size == 0:
        return "genese"
    with open(chaine, "rb") as f:
        f.seek(0, 2)
        fin, pas, bloc = f.tell(), 65536, b""
        while fin > 0:
            debut = max(0, fin - pas)
            f.seek(debut)
            bloc = f.read(fin - debut) + bloc
            lignes = bloc.strip().splitlines()
            if len(lignes) > 1 or debut == 0:
                return json.loads(lignes[-1])["empreinte"]
            fin = debut
    return "genese"


def _rejouer(chaine: Path):
    """(état, intacte, numéro de la première ligne fautive ou None, nombre de lignes)."""
    etat, precedent, rompue, n = {}, "genese", None, 0
    if not chaine.exists():
        return etat, True, None, 0
    with open(chaine, encoding="utf-8") as f:
        for numero, l in enumerate(f, 1):
            if not l.strip():
                continue
            n += 1
            x = None
            try:
                x = json.loads(l)
                if "modifiees" in x:                   # 0.10.5 (format de la seconde instance)
                    etat.update(x["modifiees"])
                    for p in x["retirees"]:
                        etat.pop(p, None)
                    calcul = [x["precedent"], x["modifiees"], x["retirees"]]
                elif x.get("complet", True):           # ancien format : l'état complet
                    etat = dict(x["pages"])
                    calcul = [x["precedent"], x["pages"]]
                else:                                  # 0.10.4 : pages changées, null = retirée
                    for p, h in x["pages"].items():
                        if h is None:
                            etat.pop(p, None)
                        else:
                            etat[p] = h
                    calcul = [x["precedent"], x["pages"], "changees"]
                bon = x["precedent"] == precedent and x["empreinte"] == _empreinte(calcul)
            except (ValueError, KeyError, TypeError, AttributeError):
                bon = False
            if not bon and rompue is None:
                rompue = numero
            if isinstance(x, dict):
                precedent = x.get("empreinte", precedent)
    return etat, rompue is None, rompue, n


def etat_chaine_pages(dossier_pages: Path) -> Tuple[Dict[str, str], bool]:
    """L'état des pages selon la chaîne (nom → empreinte), rejouée ligne à ligne, et si la chaîne est intègre : chaque
    ligne relie bien la précédente et son empreinte se recalcule. Anciennes lignes comprises. (API de la seconde instance.)"""
    etat, intacte, _, _ = _rejouer(Path(dossier_pages) / ".chaine.jsonl")
    return etat, intacte


def chainer(dossier_pages: Path, lot: str, maintenant: datetime) -> Dict:
    """Ajoute la ligne d'une écriture : les pages changées ou retirées depuis la ligne précédente. L'APPELANT tient le
    verrou de la consolidation (un seul écrivain). Rend la ligne écrite."""
    dossier_pages = Path(dossier_pages)
    dossier_pages.mkdir(parents=True, exist_ok=True)
    chaine, f_cache = dossier_pages / ".chaine.jsonl", dossier_pages / CACHE_CHAINE
    cache = lire_json(f_cache, {})
    precedent = _derniere_empreinte(chaine)
    if cache.get("precedent") != precedent:            # cache absent ou en retard : l'état se rejoue depuis la chaîne
        etat, _ok = etat_chaine_pages(dossier_pages)
        cache = {"precedent": precedent, "pages": {n: [h, None, None] for n, h in etat.items()}}
    avant, actuel = cache["pages"], {}
    for f in sorted(dossier_pages.glob("*.md")):
        st = f.stat()
        vu = avant.get(f.name)
        actuel[f.name] = (vu if vu and vu[1] == st.st_mtime_ns and vu[2] == st.st_size
                          else [sha256_fichier(f), st.st_mtime_ns, st.st_size])
    modifiees = {n: v[0] for n, v in actuel.items() if (avant.get(n) or [None])[0] != v[0]}
    retirees = sorted(n for n in avant if n not in actuel)
    ligne = {"lot": lot, "ts": maintenant.isoformat(timespec="seconds"), "modifiees": modifiees, "retirees": retirees,
             "precedent": precedent, "empreinte": _empreinte([precedent, modifiees, retirees])}
    ajouter_ligne_jsonl(chaine, ligne)
    ecrire_json(f_cache, {"precedent": ligne["empreinte"], "pages": actuel})
    return ligne


def verifier(racine: Path) -> Dict:
    """Pour le bulletin : la chaîne rejouée est-elle intègre, et décrit-elle les pages réelles ? Une page touchée depuis
    la dernière ligne (à la main, par un outil) apparaît en écart jusqu'au prochain passage, qui la notera.
    Rend {"statut": "absente" | "intacte" | "rompue" | "ecarts", "lignes", "pages", "ecarts", "ligne"}."""
    dossier = Path(racine) / "pages"
    chaine = dossier / ".chaine.jsonl"
    if not chaine.exists():
        return {"statut": "absente", "lignes": 0, "pages": 0, "ecarts": []}
    etat, intacte, rompue, n = _rejouer(chaine)
    if not intacte:
        return {"statut": "rompue", "ligne": rompue, "lignes": n, "pages": len(etat), "ecarts": []}
    reel = {p.name: sha256_fichier(p) for p in sorted(dossier.glob("*.md"))}
    ecarts = sorted(set(reel) ^ set(etat) | {k for k in reel if k in etat and reel[k] != etat[k]})
    return {"statut": "ecarts" if ecarts else "intacte", "lignes": n, "pages": len(reel), "ecarts": ecarts}
