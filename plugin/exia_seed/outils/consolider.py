#!/usr/bin/env python3
"""Consolidation d'EXIA SEED hors conversation — pour le cron de fin de journée, sans agent.

Ferme le lot de brut ouvert s'il date d'un jour passé (toujours, avec --forcer), puis consolide le
brut et le registre en attente. SILENCIEUX quand tout va bien : un cron sans sortie ne coûte aucun
token et ne notifie personne. Seule une anomalie est imprimée (et donc livrée).

    python3 /opt/data/plugins/exia_seed/outils/consolider.py --forcer     # le cron de 23h55
    python3 /opt/data/plugins/exia_seed/outils/consolider.py --verbeux    # à la main : le rapport
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))          # …/plugins

from exia_seed import _etiquette, config as _config                     # noqa: E402
from exia_seed.consolidation import Consolidateur, appel_llm_hermes, modele_principal  # noqa: E402
from exia_seed.ingestion import Brut                                     # noqa: E402
from exia_seed.reglages import MemoireNonCreee, appliquer as appliquer_reglages, groupe as groupe_reglage  # noqa: E402
from exia_seed.util import fuseau, maintenant                            # noqa: E402


PASSAGES_MAX = 40
PASSAGES_MAX_ECHANGES = 400


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--forcer", action="store_true", help="fermer aussi le lot du jour")
    ap.add_argument("--verbeux", action="store_true", help="afficher le rapport même si tout va bien")
    a = ap.parse_args()

    from hermes_constants import get_hermes_home
    # Le cron tourne dans un processus à part : sans cette ligne, ses journaux n'allaient nulle
    # part (revue du 23/09/2026). Ils rejoignent désormais agent.log et errors.log.
    try:
        from hermes_logging import setup_logging
        setup_logging()
    except Exception:
        pass
    # A1 (15/11/2026) : réglages vérifiés ; un réglage de consolidation faux met la consolidation EN PAUSE
    # (le lot du jour se ferme quand même : le brut est en sécurité et attend le rattrapage).
    reg, codes, invalides = _config.charger_avec_codes()
    if "dossier" in invalides:
        print(json.dumps({"statut": "en_pause", "code": "ES-CFG-07", "cles": ["dossier"]}, ensure_ascii=False))
        return 0
    racine = Path(get_hermes_home()) / reg["dossier"]
    try:
        reg, en_pause = appliquer_reglages(racine, reg, codes, invalides)
    except MemoireNonCreee:
        print(json.dumps({"statut": "en_pause", "code": "ES-CFG-07", "cles": sorted(invalides)}, ensure_ascii=False))
        return 0
    tz = fuseau(reg["fuseau"])
    agent = _etiquette(reg["nom_agent"]) if reg.get("nom_agent") else ""       # vide : conversation sans agent

    brut = Brut(racine, reg["seuil_lot_tokens"], tz, agent, reg["langue"])
    ouvert = brut.lot_ouvert()
    if ouvert and (a.forcer or ouvert.get("jour") != maintenant(tz).date().isoformat()):
        brut.fermer("fin_de_journee")
    if en_pause:
        # Une anomalie s'imprime (le cron la livre) : l'administrateur est prévenu, rien n'est consolidé.
        print(json.dumps({"statut": "en_pause", "code": "ES-CFG-05",
                          "cles": sorted(c for c in invalides if groupe_reglage(c) == "consolidation")},
                         ensure_ascii=False))
        return 0

    canal = reg.get("canal") or {}
    annuaire = {_etiquette(canal["correspondant"]): str(canal.get("description") or "")} if canal.get("correspondant") else {}
    modele = reg.get("consolidation_modele") or ""                     # docs/17 §11 : vide = modèle principal
    cons = Consolidateur(racine, tz, appel_llm_hermes(reg["consolidation_effort"], modele=modele), modele=modele or modele_principal(),
                      max_tokens_entree=reg["consolidation_max_tokens_entree"], nom_agent=agent,
                      nom_utilisateur=_etiquette(reg["nom_utilisateur"]) if reg.get("nom_utilisateur") else "",
                      interlocuteurs=[_etiquette(n) for n in (reg.get("interlocuteurs") or ())],
                      fiches=bool(reg.get("fiches", True)),
                      consigne=reg.get("consolidation_consigne") or "production",
                      observateur_k=int(reg.get("catalogue_observateur_k") or 0),
                      cible_k=int(reg.get("catalogue_cible_k") or 0),
                      par_echange=bool(reg.get("consolidation_par_echange")),
                      retrait_retroactif=bool(reg.get("retrait_retroactif")), annuaire=annuaire,
                      paroles_agent=reg.get("paroles_agent") or "refuser",
                      garde_disque=float(reg.get("garde_disque") or 90))
    # docs/20 §10 : des passages de 10 000 tokens au plus — on enchaîne jusqu'à épuisement des lots, sans boucler
    # sur un lot qui échoue (garde-fou : PASSAGES_MAX)
    r, faits, passages = {"statut": "rien"}, 0, 0
    # « 1 échange par lot » : un passage par échange — une journée en compte 20 à 80 ; ce qui dépasse attend la nuit suivante
    maximum = PASSAGES_MAX_ECHANGES if cons.par_echange else PASSAGES_MAX
    def etat():
        # l'avancement : lots et notes en attente, et (« 1 échange par lot ») les échanges déjà consolidés d'un lot
        ech = cons._consolide_echanges
        return (list(cons.lots_en_attente()), len(cons.registre.en_attente()), ech.stat().st_size if ech.exists() else 0)
    while passages < maximum:
        avant = etat()
        if not avant[0] and not avant[1] and passages:
            break
        r = cons.consolider(); passages += 1; faits += r.get("faits_retenus") or 0
        if r.get("statut") not in ("ok", "vide") or etat() == avant:
            break
    r = {**r, "passages": passages, "faits_retenus_total": faits}
    if a.verbeux or r.get("statut") not in ("ok", "rien", "vide", "deja_en_cours"):
        print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
