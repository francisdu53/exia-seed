"""EXIA SEED 0.10.6 — un mot réservé n'est jamais un nom de sujet. Conteneur jetable, vrai chargeur.

Pourquoi : la consigne dit « réutilise un nœud existant… sinon "nouveau": true ». Luna a parfois écrit "noeud": "nouveau".
Chez Nexa, une page « nouveau » a ainsi accumulé 103 faits sans rapport et 206 alias du 18 au 30/11 ; elle
s'entretenait seule (dans le catalogue montré au modèle, et par ses alias) et remontait dans des réponses hors sujet.
Ce qu'il promet, éprouvé ici : un nom réservé est remplacé par le premier alias valable (le sujet que le modèle voulait
nommer), compté dans la télémétrie ; sans alias, le fragment est refusé ; une page « nouveau » déjà présente n'est plus
montrée au modèle et n'attire plus rien par ses alias ; la consigne le dit, en français et en anglais."""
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
CO = importlib.import_module(base + ".consolidation")
L = importlib.import_module(base + ".langues")
TZ = ZoneInfo("Europe/Paris")
ENTETE = ["---", "type: raw", "date: {d}", "lang: fr", "ouvert_le: {d}T09:00:00+01:00", "---", "", "## Échanges", ""]
REPONSES, VUS = [], []


def lot(r, nom, d, lignes):
    (r / "raw" / nom).write_text("\n".join([l.format(d=d) for l in ENTETE] + lignes) + "\n", encoding="utf-8")
    with open(r / "raw" / ".chaine.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"fichier": nom, "sha256": "x", "precedent": "x"}) + "\n")


def frag(noeud, fait, src, alias=(), nouveau=True):
    return {"noeud": noeud, "nouveau": nouveau, "type_noeud": "concept", "alias": {"fr": list(alias), "en": []},
            "section": "semantic", "fait": fait, "src": [src], "conf": 1.0, "speaker": "francis", "concepts": []}


def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    VUS.append(messages)
    return json.dumps({"fragments": REPONSES.pop(0), "concepts_nouveaux": {}}, ensure_ascii=False)


def passer(r):
    return CO.Consolidateur(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False).consolider()


def memoire():
    r = Path(tempfile.mkdtemp(prefix="reserve-")); (r / "raw").mkdir(); (r / "pages").mkdir()
    (r / ".langue").write_text("fr\n", encoding="utf-8")
    return r


def tele(r):
    return [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()][-1]


print("── 1. « nouveau » comme nom : remplacé par le premier alias ──")
r = memoire()
lot(r, "2026-11-29_01.md", "2026-11-29", ["[19:01 francis] Pour le poulet rôti, je fais une sauce à l'estragon.",
                                         "[19:02 francis] J'ai acheté un parapluie bleu."])
REPONSES.append([frag("nouveau", "Francis fait une sauce à l'estragon pour le poulet rôti", "raw/2026-11-29_01.md:10",
                      alias=["sauce pour poulet rôti"]),
                 frag("nouveau", "Francis a acheté un parapluie bleu", "raw/2026-11-29_01.md:11")])
passer(r)
noms = sorted(f.stem for f in (r / "pages").glob("*.md"))
verif("aucune page « nouveau »", "nouveau" not in noms, str(noms))
verif("le fait va au sujet nommé par son alias", any("sauce" in n and "poulet" in n for n in noms), str(noms))
t = tele(r)
verif("sans alias : le fragment est refusé, avec sa raison", any(x["raison"].startswith("nom de nœud réservé") for x in t["rejets"])
      and not any("parapluie" in n for n in noms), str(t["rejets"]))
verif("la télémétrie compte le renommage", t.get("noeuds_renommes") == 1, str(t.get("noeuds_renommes")))
shutil.rmtree(r)

print("── 2. une page « nouveau » déjà là (comme chez Nexa) n'attire plus rien ──")
r = memoire()
(r / "pages" / "nouveau.md").write_text(
    "---\nnode: nouveau\nnode_type: concept\naliases:\n  fr:\n  - sauce pour poulet rôti\n  - Boulangerie Martin\n  en: []\n"
    "created: 2026-11-18\nupdated: 2026-11-30\n---\n\n## Semantic\n- La Boulangerie Martin livre le mardi <!-- src:raw/x.md:1 -->\n",
    encoding="utf-8")
lot(r, "2026-11-30_01.md", "2026-11-30", ["[09:01 francis] La Boulangerie Martin a rappelé ce matin pour la commande."])
REPONSES.append([frag("boulangerie_martin", "La Boulangerie Martin a rappelé Francis pour la commande", "raw/2026-11-30_01.md:10", alias=["Boulangerie Martin"],
                      nouveau=False)])
passer(r)
invite = "\n".join(m["content"] for m in VUS[-1])
verif("le catalogue montré au modèle ne contient plus la page « nouveau » ni ses alias",
      "- nouveau (" not in invite and "poulet" not in invite)
verif("le fait sur la boulangerie va à son propre sujet, pas à « nouveau » (l'alias n'attire plus)",
      (r / "pages" / "boulangerie-martin.md").exists() and "commande" not in (r / "pages" / "nouveau.md").read_text(encoding="utf-8"))
verif("la page existante n'est pas touchée (la réparation est un autre outil)",
      "La Boulangerie Martin livre le mardi" in (r / "pages" / "nouveau.md").read_text(encoding="utf-8"))
shutil.rmtree(r)

print("── 3. la consigne le dit, en français et en anglais ──")
fr, en = L.masque("fr"), L.masque("en")
verif("français", "jamais le mot « nouveau »" in fr.consigne_consolidation_petit_modele("francis")
      and "jamais le mot « nouveau »" in fr.consigne_consolidation(True, "francis"))
verif("anglais", 'never the word "nouveau"' in en.consigne_consolidation_petit_modele("francis")
      and 'never the word "nouveau"' in en.consigne_consolidation(True, "francis"))
verif("les mots réservés couvrent les deux langues", {"nouveau", "new", "noeud", "node", "true", "none"} <= CO.NOEUDS_RESERVES)

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
