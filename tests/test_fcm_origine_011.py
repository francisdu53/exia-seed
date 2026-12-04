"""EXIA SEED 0.11 — la FCM selon sa règle d'origine, le classement « texte + FCM » et la liste ciblée à l'écriture (03/12/2026).
Conteneur jetable, vrai chargeur, modèle factice. Mesures à l'échelle : docs/25.
1. `propager_origine` : l'indice s'ajoute (une entrée faible n'éteint plus un nœud), le calcul va à l'équilibre, `propagate` est inchangé.
2. `classer_sujets` : le texte et l'association se complètent ; le classement se rejoue à l'identique.
3. `catalogue_cible_k` : le modèle ne voit que les sujets trouvés + règles + utilisateur ; un nom non montré rejoint quand même sa page ;
   une panne de la sélection rend la liste entière ; 0 = comme avant ; le réglage est validé."""
import importlib, json, shutil, sys, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
sys.path.insert(0, "/opt/hermes")
ok = ko = 0
def verif(nom, cond, detail=""):
    global ok, ko
    ok += bool(cond); ko += (not cond)
    print(f"  {'✓' if cond else '✗'} {nom}" + (f" — {detail}" if detail else ""))

from plugins.memory import load_memory_provider
base = type(load_memory_provider("exia_seed")).__module__
CR, RP, CO, OB, G, RG, IN = (importlib.import_module(base + x) for x in (".creux", ".rappel", ".consolidation", ".observateur", ".graphe", ".reglages", ".ingestion"))
TZ = ZoneInfo("Europe/Paris"); VUS, REPONSES = [], []

print("── 1. la règle d'origine ──")
mo = CR.MoteurCreux(["a", "b", "c", "d"], [("a", "b", 0.8), ("b", "c", 0.8)])
repos_o = mo.propager_origine({}); A = mo.propager_origine({"a": 0.3}); idx = mo.index
verif("une entrée faible ne fait pas descendre son nœud sous le repos", A[idx["a"]] >= repos_o[idx["a"]], f"{A[idx['a']]:.3f} ≥ {repos_o[idx['a']]:.3f}")
ancien = mo.propagate({"a": 0.3}).activations
verif("(la propagation en service, elle, fige l'entrée à 0,3 : inchangée)", abs(ancien["a"] - 0.3) < 1e-9)
B = mo.propager_origine({"a": 1.0})
verif("l'effet d'un sujet arrive jusqu'au voisin de son voisin, et pas au nœud isolé", B[idx["c"]] - repos_o[idx["c"]] > 1e-4 and B[idx["d"]] - repos_o[idx["d"]] < 1e-9,
      f"c {B[idx['c']] - repos_o[idx['c']]:.3f} · d {B[idx['d']] - repos_o[idx['d']]:.3f}")
C2 = mo.propager_origine({"a": 1.0}); verif("à l'équilibre : un second calcul donne le même vecteur", np.allclose(B, C2))

print("── 2. le classement « texte + FCM » ──")
r = Path(tempfile.mkdtemp(prefix="fcm011-")); (r / "pages").mkdir(); (r / "raw").mkdir(); (r / ".langue").write_text("fr\n", encoding="utf-8")
def page(n, faits, typ="concept", alias=()):
    al = "".join(f"  - {x}\n" for x in alias)
    (r / "pages" / f"{n.replace('_', '-')}.md").write_text(f"---\nnode: {n}\nnode_type: {typ}\naliases:\n  fr:\n{al}  en: []\ncreated: 2026-12-01\nupdated: 2026-12-01\n---\n\n## Sémantique\n"
        + "".join(f"- {f} <!-- conf:1.0 src:raw/x.md:{k} dit_le:2026-12-01T10:00 speaker:francis concepts:{c} -->\n" for k, (f, c) in enumerate(faits, 1)), encoding="utf-8")
page("francis", [("Francis aime la randonnée", "loisirs")], "entite", ["Francis"])
page("garage_martin", [("Le garage Martin fait les vidanges de la Polo", "vehicule,entretien"), ("Le garage Martin ferme le samedi", "vehicule")], "entite", ["garage Martin"])
page("controle_technique", [("Le contrôle technique de la voiture est à faire avant mars", "vehicule,entretien")])
page("recettes", [("La tarte aux pommes demande trois pommes", "cuisine")])
page("relances_assistant", [("Toujours confirmer un rendez-vous par écrit", "rendez_vous")], "etat_agent")
G.calculer(r, implicites=("francis", "nexa"))
R = RP.Rappeleur(r, implicites=("francis", "nexa")); m = R.memoire(); presents = set(m.fichiers) - {"francis", "nexa"}
cl = RP.classer_sujets(R, m, "Le garage Martin a appelé pour la vidange", presents)
verif("le sujet nommé par le texte vient en tête", cl[:1] == ["garage_martin"], str(cl))
verif("un sujet voisin par le sens (même concept « entretien ») suit, avant le sujet sans rapport",
      "controle_technique" in cl and ("recettes" not in cl or cl.index("controle_technique") < cl.index("recettes")), str(cl))
verif("le classement se rejoue à l'identique", cl == RP.classer_sujets(R, m, "Le garage Martin a appelé pour la vidange", presents))

print("── 3. la liste ciblée à l'écriture ──")
lot = ["---", "type: raw", "date: 2026-12-04", "lang: fr", "ouvert_le: 2026-12-04T09:00:00+01:00", "---", "", "## Échanges", "",
       "[09:01 francis] Le garage Martin m'a rappelé pour la vidange de la Polo.", "[09:02 nexa] C'est noté."]
def remettre_lot():
    (r / "raw" / "2026-12-04_01.md").write_text("\n".join(lot) + "\n", encoding="utf-8")
    (r / "raw" / ".chaine.jsonl").write_text(json.dumps({"fichier": "2026-12-04_01.md", "sha256": "x", "precedent": "x"}) + "\n", encoding="utf-8")
    for f in (".consolide.jsonl", ".consolide_echanges.jsonl"):
        (r / "raw" / f).unlink(missing_ok=True)
def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    VUS.append(messages[-1]["content"])
    return json.dumps({"fragments": REPONSES.pop(0) if REPONSES else [], "concepts_nouveaux": {}}, ensure_ascii=False)
def frag(noeud, fait, alias=()):
    return {"noeud": noeud, "nouveau": False, "type_noeud": "concept", "alias": {"fr": list(alias), "en": []}, "section": "semantic", "fait": fait,
            "src": ["raw/2026-12-04_01.md:10"], "conf": 1.0, "speaker": "francis", "concepts": []}
def passer(**k):
    return CO.Consolidateur(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False, **k).consolider()
catalogue = lambda: VUS[-1].split("NŒUDS EXISTANTS")[1].split("CONCEPTS EXISTANTS")[0]
remettre_lot(); VUS.clear(); passer(cible_k=1)
c = catalogue()
verif("liste ciblée : le sujet trouvé est montré", "- garage_martin (" in c, c.strip()[:200])
verif("liste ciblée : la page de règles et celle de l'utilisateur sont toujours montrées", "- relances_assistant (" in c and "- francis (" in c)
verif("liste ciblée : un sujet sans rapport n'est pas montré", "- recettes (" not in c)
remettre_lot(); REPONSES.append([frag("recettes", "Le garage Martin a rappelé Francis pour la vidange de la Polo")]); passer(cible_k=1)
verif("le modèle nomme une page existante qu'on ne lui a pas montrée : le fait la rejoint, aucune page en double",
      "rappelé Francis" in (r / "pages" / "recettes.md").read_text(encoding="utf-8") and len(list((r / "pages").glob("recettes*.md"))) == 1)
remettre_lot(); VUS.clear(); passer(cible_k=0)
verif("réglage à 0 : la liste entière, comme avant", "- recettes (" in catalogue() and "- controle_technique (" in catalogue())
vrai = OB.selection
OB.selection = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("panne simulée"))
try:
    remettre_lot(); VUS.clear(); passer(cible_k=1)
    verif("une panne de la sélection rend la liste entière (jamais de liste vide)", "- recettes (" in catalogue())
finally:
    OB.selection = vrai
tel = [json.loads(l) for l in (r / "telemetrie" / "catalogue_observateur.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
verif("l'observateur note la méthode et la taille de la liste montrée", any(x.get("methode") == "texte+fcm" and x.get("montrees") for x in tel), str(tel[:1])[:200])
verif("le réglage est connu et validé", "catalogue_cible_k" in RG.REGLES if hasattr(RG, "REGLES") else "catalogue_cible_k" in (Path(RG.__file__).read_text(encoding="utf-8")))
shutil.rmtree(r)
print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
