#!/usr/bin/env python3
"""Remettre en attente des notes du registre (EXIA SEED 0.10.8, 03/12/2026).

Pourquoi : jusqu'à la 0.10.7, une note que le modèle ignorait, ou dont le fait était refusé au contrôle, était marquée
intégrée SANS PAGE et n'était plus jamais reproposée (42 notes sur 154 chez Nexa). Leur texte est resté dans registre.md :
rien n'est perdu. Cet outil les remet en file (une ligne « a_reprendre », ajout seul) ; la consolidation suivante les relit,
seules, avant les échanges.

  python outils/reprendre_notes.py --racine /opt/data/memoire liste            # ce qui est concerné — rien ne change
  python outils/reprendre_notes.py --racine /opt/data/memoire reprendre --sans-page
  python outils/reprendre_notes.py --racine /opt/data/memoire reprendre --non-retenues
  python outils/reprendre_notes.py --racine /opt/data/memoire reprendre --ids ab12cd34 ef56ab78
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))          # …/plugins
from exia_seed import config as _config  # noqa: E402
from exia_seed.registre import Registre  # noqa: E402
from exia_seed.util import fuseau  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--racine", required=True)
    sp = ap.add_subparsers(dest="action", required=True)
    sp.add_parser("liste")
    r = sp.add_parser("reprendre")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--sans-page", action="store_true")
    g.add_argument("--non-retenues", action="store_true")
    g.add_argument("--ids", nargs="+")
    a = ap.parse_args()
    reg = Registre(Path(a.racine), fuseau(_config.charger().get("fuseau") or "Europe/Paris"))
    textes = {e["id"]: e for e in reg.entrees()}
    sans, non = reg.sans_page(), reg.non_retenues()
    if a.action == "liste":
        print(json.dumps({"sans_page": len(sans), "non_retenues": len(non), "en_attente": len(reg.en_attente()),
                          "notes": [{"id": x["id"], "etat": x.get("etat", "integre"), "date": textes.get(x["id"], {}).get("date"),
                                     "debut": textes.get(x["id"], {}).get("texte", "")[:80]} for x in sans + non]}, ensure_ascii=False, indent=1))
        return 0
    cibles = [x["id"] for x in sans] if a.sans_page else [x["id"] for x in non] if a.non_retenues else a.ids
    inconnues = [i for i in cibles if i not in textes]
    for i in cibles:
        if i in textes:
            reg.reprendre(i)
    print(json.dumps({"remises_en_attente": len(cibles) - len(inconnues), "inconnues": inconnues, "en_attente": len(reg.en_attente())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
