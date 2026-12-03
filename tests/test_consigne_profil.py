"""EXIA SEED — la page de l'utilisateur est un profil, pas un fourre-tout (03/12/2026). Conteneur jetable, vrai chargeur.

Pourquoi : la consigne rattachait santé, famille, contraintes et habitudes au nœud de l'utilisateur ; en dix semaines, la page avait reçu 381 faits.
Ce qui est éprouvé ici (sans modèle) : la consigne le dit en français et en anglais, et elle est bien envoyée ; un sujet nouveau qui n'est que le
nom de l'utilisateur mal écrit rejoint sa page, sans y laisser d'alias ; un vrai prénom proche, prononcé, garde son sujet.
Où le modèle range VRAIMENT les faits se mesure à part, avec un modèle."""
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
base = type(load_memory_provider("exia_seed")).__module__
CO, L = importlib.import_module(base + ".consolidation"), importlib.import_module(base + ".langues")
REPONSES, VUS = [], []


def frag(noeud, fait, n, alias=()):
    return {"noeud": noeud, "nouveau": True, "type_noeud": "concept", "alias": {"fr": list(alias), "en": []}, "section": "semantic", "fait": fait,
            "src": [f"raw/2026-12-03_01.md:{n}"], "conf": 1.0, "speaker": "francis", "concepts": []}


def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    VUS.append(messages)
    return json.dumps({"fragments": REPONSES.pop(0), "concepts_nouveaux": {}}, ensure_ascii=False)


def memoire(avec_page=True):
    r = Path(tempfile.mkdtemp(prefix="profil-")); (r / "raw").mkdir(); (r / "pages").mkdir(); (r / ".langue").write_text("fr\n", encoding="utf-8")
    if avec_page:
        (r / "pages" / "francis.md").write_text("---\nnode: francis\nnode_type: entite\naliases:\n  fr:\n  - Francis\n  en: []\ncreated: 2026-09-23\nupdated: 2026-12-01\n---\n\n"
                                                "## Semantic\n- Francis aime la randonnée <!-- src:raw/x.md:1 -->\n", encoding="utf-8")
    lignes = ["---", "type: raw", "date: 2026-12-03", "lang: fr", "ouvert_le: 2026-12-03T09:00:00+01:00", "---", "", "## Échanges", "",
              "[09:01 francis] Le carnet rouge sert maintenant aussi pour les recettes.", "[09:02 francis] Demain matin, si le temps le permet et si la route est bien dégagée, c'est Francisco qui répare mon vélo bleu."]
    (r / "raw" / "2026-12-03_01.md").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    (r / "raw" / ".chaine.jsonl").write_text(json.dumps({"fichier": "2026-12-03_01.md", "sha256": "x", "precedent": "x"}) + "\n", encoding="utf-8")
    return r


def passer(r):
    CO.Consolidateur(r, ZoneInfo("Europe/Paris"), factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False).consolider()


LIVRET = frag("francises", "Le carnet rouge sert maintenant aussi à Francis pour les recettes", 10, ["francises"])
VELO = frag("francisco", "Francisco répare le vélo bleu de Francis demain", 11, ["Francisco"])
print("── 1. le nom de l'utilisateur mal écrit ──")
r = memoire(); REPONSES.append([LIVRET, VELO]); passer(r)
noms = sorted(f.stem for f in (r / "pages").glob("*.md")); page = (r / "pages" / "francis.md").read_text(encoding="utf-8")
verif("pas de sujet « francises », le fait est dans la page de l'utilisateur", "francises" not in noms and "recettes" in page, str(noms))
verif("aucun alias parasite laissé sur la page", "francises" not in page)
verif("« Francisco », prononcé, garde son sujet", "francisco" in noms and "vélo" not in page, str(noms))
t = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()][-1]
verif("la télémétrie compte le renommage", t.get("noeuds_renommes") == 1, str(t.get("noeuds_renommes")))
shutil.rmtree(r)
r = memoire(); REPONSES.append([frag("franc", "Le carnet rouge sert maintenant aussi à Francis pour les recettes", 10)]); passer(r)
noms = sorted(f.stem for f in (r / "pages").glob("*.md"))
verif("« franc », jamais prononcé : pas de sujet", "franc" not in noms and "recettes" in (r / "pages" / "francis.md").read_text(encoding="utf-8"), str(noms)); shutil.rmtree(r)
r = memoire(); REPONSES.append([frag("francie", "Le carnet rouge sert maintenant aussi à Francis pour les recettes", 10)]); passer(r)
noms = sorted(f.stem for f in (r / "pages").glob("*.md"))
verif("« francie » (une lettre changée) : pas de sujet", "francie" not in noms and "recettes" in (r / "pages" / "francis.md").read_text(encoding="utf-8"), str(noms)); shutil.rmtree(r)
r = memoire(); REPONSES.append([frag("livret_a", "Le carnet rouge sert maintenant aussi à Francis pour les recettes", 10)]); passer(r)
verif("un sujet au nom sans rapport n'est pas touché", (r / "pages" / "livret-a.md").exists()); shutil.rmtree(r)
r = memoire(); f0 = r / "raw" / "2026-12-03_01.md"
f0.write_text(f0.read_text(encoding="utf-8").replace("Le carnet rouge sert maintenant aussi pour les recettes.", "Le franc suisse a encore monté ce matin."), encoding="utf-8")
REPONSES.append([frag("franc", "Le franc suisse a encore monté ce matin", 10)]); passer(r)
verif("« franc », prononcé, garde son sujet", (r / "pages" / "franc.md").exists()); shutil.rmtree(r)
print("── 2. sans page d'utilisateur : rien n'est redirigé ni perdu ──")
r = memoire(False); REPONSES.append([LIVRET]); passer(r)
verif("le fait est gardé", any("recettes" in f.read_text(encoding="utf-8") for f in (r / "pages").glob("*.md"))); shutil.rmtree(r)
print("── 3. la consigne ──")
fr, en = L.masque("fr").consigne_personnes("francis", "francis"), L.masque("en").consigne_personnes("francis", "francis")
verif("français : profil, et le thème qui a un sujet va dans ce sujet", "est son PROFIL" in fr and "va dans CE sujet" in fr and "Sa SANTÉ" not in fr)
verif("anglais : idem", "is their PROFILE" in en and "to THAT topic" in en and "Their HEALTH" not in en)
verif("elle est envoyée au modèle", "est son PROFIL" in VUS[-1][0]["content"])
print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
