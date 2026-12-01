"""EXIA SEED 0.10.2 — les paroles de l'agent dans la consolidation (`paroles_agent`). Conteneur jetable, vrai chargeur.

Pourquoi : chez Nexa, 62 faits en une semaine (une facture préparée, un rendez-vous et ses rappels, des décisions
d'installation) étaient refusés parce qu'ils ne reposaient que sur ses propres paroles (règle 4) — perdus pour sa mémoire.
Ce qu'il promet, éprouvé ici : par défaut (« refuser ») rien ne change ; avec « signer », un fait tiré des seules paroles
de l'agent est gardé, signé « Selon Nexa : », avec l'agent pour locuteur ; il passe le MÊME contrôle de citation (un
nombre inventé reste refusé) ; un fait de l'utilisateur n'est jamais signé ; la télémétrie compte les faits signés ;
le réglage n'accepte que « refuser » ou « signer »."""
import importlib, json, shutil, sys, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, "/opt/hermes")
ok = ko = 0
def verif(nom, cond, detail=""):
    global ok, ko
    ok += bool(cond); ko += (not cond)
    print(f"  {'✓' if cond else '✗'} {nom}" + (f" — {detail}" if detail else ""))

from plugins.memory import load_memory_provider
p = load_memory_provider("exia_seed")
base = type(p).__module__
C = importlib.import_module(base + ".consolidation").Consolidateur
RG = importlib.import_module(base + ".reglages")
TZ = ZoneInfo("Europe/Paris")
LOT = "2026-11-21_01.md"
ENTETE = ["---", "type: raw", "date: 2026-11-21", "lang: fr", "ouvert_le: 2026-11-21T09:00:00+01:00", "---", "", "## Échanges", ""]
LIGNES = ["[09:01 francis] Tu peux préparer la facture du garage Dupont pour les six véhicules ?",               # ligne 10
          "[09:05 nexa] J'ai préparé le brouillon de facture 012-2099 : 480 € HT pour six véhicules, rien n'a été envoyé."]  # 11
FRAGMENTS = [
    {"noeud": "facture_012_2099", "nouveau": True, "type_noeud": "evenement", "alias": {"fr": [], "en": []}, "section": "episodic",
     "fait": "Le brouillon de facture 012-2099 fait 480 € HT pour six véhicules et n'a pas été envoyé",
     "src": [f"raw/{LOT}:11"], "conf": 1.0, "speaker": "nexa", "concepts": []},                 # paroles de l'agent seules
    {"noeud": "facture_012_2099", "nouveau": True, "type_noeud": "evenement", "alias": {"fr": [], "en": []}, "section": "episodic",
     "fait": "Le brouillon de facture 012-2099 fait 990 € HT",
     "src": [f"raw/{LOT}:11"], "conf": 1.0, "speaker": "nexa", "concepts": []},                 # nombre inventé
    {"noeud": "garage_dupont", "nouveau": True, "type_noeud": "entite", "alias": {"fr": ["garage Dupont"], "en": []},
     "section": "semantic", "fait": "Francis demande une facture du garage Dupont pour six véhicules",
     "src": [f"raw/{LOT}:10"], "conf": 1.0, "speaker": "francis", "concepts": []}]               # paroles de l'utilisateur


def memoire():
    r = Path(tempfile.mkdtemp(prefix="paroles-")); (r / "raw").mkdir(); (r / "pages").mkdir()
    (r / ".langue").write_text("fr\n", encoding="utf-8")
    (r / "raw" / LOT).write_text("\n".join(ENTETE + LIGNES) + "\n", encoding="utf-8")
    (r / "raw" / ".chaine.jsonl").write_text(json.dumps({"fichier": LOT, "sha256": "x", "precedent": "genese"}) + "\n", encoding="utf-8")
    return r


def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    return json.dumps({"fragments": FRAGMENTS, "concepts_nouveaux": {}}, ensure_ascii=False)


def passer(**k):
    r = memoire()
    rap = C(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False, **k).consolider()
    pages = "\n".join(x.read_text(encoding="utf-8") for x in (r / "pages").glob("*.md"))
    tele = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    shutil.rmtree(r)
    return rap, pages, tele[-1]


print("── 1. par défaut : comme avant ──")
rap, pages, t = passer()
verif("le fait de l'agent est refusé (règle 4)", "480" not in pages
      and any(x["raison"] == "repose seulement sur des paroles de l'agent" for x in t["rejets"]), str(t["rejets"]))
verif("le fait de l'utilisateur est retenu, non signé", "Francis demande une facture du garage Dupont" in pages and "Selon" not in pages)
verif("la télémétrie ne change pas de forme", "faits_agent_signes" not in t)

print("── 2. paroles_agent: signer ──")
rap, pages, t = passer(paroles_agent="signer")
verif("le fait de l'agent est GARDÉ et signé « Selon Nexa : »",
      "Selon Nexa : Le brouillon de facture 012-2099 fait 480 € HT pour six véhicules" in pages, pages[:400])
verif("son locuteur est l'agent", "speaker:nexa" in next((l for l in pages.splitlines() if "480" in l), ""))
verif("un nombre inventé reste refusé (même contrôle de citation)", "990" not in pages
      and any(x["raison"].startswith("nombre absent des sources") for x in t["rejets"]), str(t["rejets"]))
verif("le fait de l'utilisateur n'est jamais signé", "- Francis demande une facture du garage Dupont" in pages)
verif("la télémétrie compte 1 fait signé", t.get("faits_agent_signes") == 1, str(t.get("faits_agent_signes")))

print("── 3. réglage ──")
verif("« refuser » et « signer » acceptés, toute autre valeur refusée",
      RG.valide("paroles_agent", "refuser") and RG.valide("paroles_agent", "signer") and not RG.valide("paroles_agent", "garder"))

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
