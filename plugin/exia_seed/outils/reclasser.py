"""Reclasser les faits d'une page fourre-tout dans les bons sujets (EXIA SEED 0.10.6, 01/12/2026).

Pourquoi : jusqu'à la 0.10.5, un modèle de consolidation pouvait écrire "noeud": "nouveau" (au lieu de "nouveau": true) ;
chez Nexa, une page « nouveau » a ainsi reçu 117 faits sans rapport du 18 au 30/11. La 0.10.6 empêche que cela se
reproduise ; cet outil répare une page déjà faite.

Deux temps, chacun relançable :
  plan       lit la page et les sujets existants, demande au modèle où ranger chaque fait (un sujet existant, ou un
             nouveau sujet nommé), contrôle ses réponses, écrit le plan en JSON. RIEN n'est modifié dans la mémoire.
  appliquer  sous le verrou de la consolidation : déplace chaque fait du plan TEL QUEL — même texte, mêmes métadonnées
             (dates, source, locuteur, « Selon … ») — vers son sujet, crée les sujets nouveaux, supprime la page si elle
             est vide ; recalcule l'index et le graphe, inscrit la chaîne des pages, une ligne au journal, un commit.
Le modèle ne choisit que le RANGEMENT : aucun fait n'est réécrit ni inventé. Un fait que le modèle n'a pas su ranger
reste où il est.
  python outils/reclasser.py --racine /opt/data/memoire --page nouveau plan --sortie plan.json [--modele gpt-6.1-sol]
  python outils/reclasser.py --racine /opt/data/memoire appliquer --plan plan.json
"""
import argparse
import fcntl
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, "/opt/hermes")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))          # …/plugins
from exia_seed import chaine as _chaine, config as _config, graphe as _graphe, langues as _langues  # noqa: E402
from exia_seed import oubli as _oubli, pages as _pages  # noqa: E402
from exia_seed.consolidation import NOEUDS_RESERVES, Consolidateur, appel_llm_hermes  # noqa: E402

PAR_APPEL = 20


def _source(racine: Path, src: str) -> str:
    """La première ligne citée par le fait, pour donner son contexte au modèle (300 caractères)."""
    for ref in (src or "").split(","):
        m = re.match(r"raw/([^:]+):(\d+)", ref.strip())
        f = racine / "raw" / m.group(1) if m else None
        if f and f.exists():
            lignes = f.read_text(encoding="utf-8").splitlines()
            n = int(m.group(2))
            if 0 < n <= len(lignes):
                return lignes[n - 1][:300]
    return ""


def _json(texte: str) -> dict:
    m = re.search(r"\{.*\}", texte or "", re.S)
    return json.loads(m.group(0)) if m else {}


def plan(racine: Path, page_nom: str, appel, modele: str) -> dict:
    page = _pages.Page.charger(racine / "pages" / _pages.fichier_de(page_nom))
    faits = _oubli.faits_de(page)
    visibles = [p for p in _pages.lister(racine / "pages")
                if p.entete.get("node") not in NOEUDS_RESERVES and p.entete.get("node") != page_nom]
    existants = {p.entete.get("node"): p for p in visibles}
    nouveaux = {}                                        # nom → {type_noeud, alias}, partagé entre les appels
    T = _langues.de_la_memoire(racine).textes          # les textes vivent dans les masques de langue
    t_sujets, t_faits, t_src = T["reclasser_sujets"], T["reclasser_faits"], T["reclasser_source"]
    affectes, reste = {}, list(range(len(faits)))
    for essai in range(2):                               # un second tour, plus petit, pour ce qui manque
        taille = PAR_APPEL if essai == 0 else 5
        for k in range(0, len(reste), taille):
            lot = reste[k:k + taille]
            catalogue = "\n".join(
                f"- {n} ({p.entete.get('node_type')}) : " + ", ".join(a for l in (p.entete.get("aliases") or {}).values() for a in (l or []))
                for n, p in existants.items())
            catalogue += "".join(f"\n- {n} ({v['type_noeud']}) : " + ", ".join(a for l in v["alias"].values() for a in l)
                                 for n, v in nouveaux.items())
            demande = "\n".join(f"[{i}] {faits[i]['fait']}" + (f"  ({t_src} : « {s} »)" if (s := _source(racine, faits[i]['meta'].get('src'))) else "")
                                for i in lot)
            try:
                rep = _json(appel([{"role": "system", "content": T["reclasser_consigne"]},
                                   {"role": "user", "content": f"{t_sujets} :\n{catalogue}\n\n{t_faits} :\n{demande}"}]))
            except Exception as e:                       # une panne d'appel : ces faits restent non classés
                print(f"appel en échec ({type(e).__name__}) pour {len(lot)} faits", file=sys.stderr)
                continue
            for a in rep.get("affectations") or []:
                try:
                    i = int(a.get("i"))
                except (TypeError, ValueError):
                    continue
                n = _pages.slug(str(a.get("noeud") or ""))
                if i not in lot or not n or n in NOEUDS_RESERVES or n == page_nom:
                    continue
                if n not in existants and n not in nouveaux:
                    alias = {c: [str(x) for x in (a.get("alias") or {}).get(c) or []][:3] for c in ("fr", "en")}
                    ty = a.get("type_noeud") if a.get("type_noeud") in ("entite", "concept", "evenement", "etat_agent") else "concept"
                    nouveaux[n] = {"type_noeud": ty, "alias": alias}
                affectes[i] = n
        reste = [i for i in range(len(faits)) if i not in affectes]
        if not reste:
            break
    return {"page": page_nom, "modele": modele, "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "faits": [{"ligne": f["ligne"], "section": f["section"], "fait": f["fait"], "noeud": affectes[i],
                       "nouveau": affectes[i] in nouveaux} for i, f in enumerate(faits) if i in affectes],
            "nouveaux_sujets": nouveaux,
            "non_classes": [faits[i]["ligne"] for i in reste]}


def appliquer(racine: Path, p: dict, tz) -> dict:
    reg = _config.charger()
    maintenant = datetime.now(tz)
    jour = maintenant.date().isoformat()
    dossier = racine / "pages"
    with open(racine / ".verrou-consolidation", "a+") as verrou:
        fcntl.flock(verrou, fcntl.LOCK_EX)               # attend une consolidation en cours
        source = _pages.Page.charger(dossier / _pages.fichier_de(p["page"]))
        par_noeud = {x.entete.get("node"): x for x in _pages.lister(dossier)}
        lignes = {l for s in source.sections.values() for l in s}
        touchees, deplaces, absents = set(), 0, 0
        for f in p["faits"]:
            if f["ligne"] not in lignes:                 # déjà déplacé (relance) ou changé depuis le plan
                absents += 1
                continue
            cible = par_noeud.get(f["noeud"])
            if cible is None:
                d = p["nouveaux_sujets"].get(f["noeud"]) or {"type_noeud": "concept", "alias": {}}
                cible = _pages.Page.nouvelle(dossier, f["noeud"], d["type_noeud"], d["alias"], jour, "reclassement")
                par_noeud[f["noeud"]] = cible
            if f["ligne"] not in cible.sections.setdefault(f["section"], []):
                cible.sections[f["section"]].append(f["ligne"])
            source.sections[f["section"]].remove(f["ligne"])
            lignes.discard(f["ligne"])
            cible.entete["updated"] = jour
            touchees.add(f["noeud"])
            deplaces += 1
        for n in touchees:
            par_noeud[n].ecrire()
        restants = sum(len(s) for s in source.sections.values())
        if restants == 0:
            source.chemin.unlink()
        else:
            source.ecrire()
        cons = Consolidateur(racine, tz, lambda m: "{}", modele="reclassement",
                             nom_agent=reg.get("nom_agent") or "", nom_utilisateur=reg.get("nom_utilisateur") or "")
        cons._ecrire_index()
        _graphe.calculer(racine, implicites=(reg.get("nom_utilisateur") or "", reg.get("nom_agent") or ""))
        _chaine.chainer(dossier, f"reclassement_{maintenant.strftime('%Y-%m-%d_%H%M%S')}", maintenant)
        message = (f"reclassement — {deplaces} faits de « {p['page']} » rangés dans {len(touchees)} sujets "
                   f"({len([n for n in touchees if n in p['nouveaux_sujets']])} nouveaux)")
        with open(racine / "log.md", "a", encoding="utf-8") as j:
            j.write(f"\n## [{jour}] {message}\n")
        git = cons._git_commit(message)
    return {"deplaces": deplaces, "sujets": len(touchees), "absents": absents, "restants_dans_la_page": restants,
            "page_supprimee": restants == 0, "git": git}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--racine", required=True, help="dossier de la mémoire")
    ap.add_argument("--page", default="nouveau", help="le nœud de la page à reclasser (défaut : nouveau)")
    sp = ap.add_subparsers(dest="action", required=True)
    a_plan = sp.add_parser("plan")
    a_plan.add_argument("--sortie", required=True)
    a_plan.add_argument("--modele", default="", help="modèle du rangement (défaut : celui de la consolidation)")
    a_app = sp.add_parser("appliquer")
    a_app.add_argument("--plan", required=True)
    a = ap.parse_args()
    racine = Path(a.racine)
    reg = _config.charger()
    tz = ZoneInfo(reg.get("fuseau") or "Europe/Paris")
    if a.action == "plan":
        modele = a.modele or reg.get("consolidation_modele") or ""
        r = plan(racine, _pages.slug(a.page), appel_llm_hermes(reg.get("consolidation_effort") or "low", modele=modele), modele)
        Path(a.sortie).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({"faits_ranges": len(r["faits"]), "vers_sujets_existants": len({f["noeud"] for f in r["faits"] if not f["nouveau"]}),
                          "sujets_nouveaux": len(r["nouveaux_sujets"]), "non_classes": len(r["non_classes"])}, ensure_ascii=False))
    else:
        print(json.dumps(appliquer(racine, json.loads(Path(a.plan).read_text(encoding="utf-8")), tz), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
