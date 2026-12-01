"""EXIA SEED 0.10.3 — un passage ne réécrit que les pages qu'il touche (correction A de la seconde instance) ; l'historique git se
compacte une fois par semaine. Conteneur jetable, vrai chargeur.

Pourquoi : chaque passage réécrivait TOUTES les pages et les relisait trois fois (index, graphe) ; à 949 pages,
2,46 s → 1,38 s par passage. Et sans compactage, chaque commit laisse des objets en vrac : chez Nexa, 110 Mo pour 369
commits, 4 Mo après « git gc ».
Ce qu'il promet, éprouvé ici : une page que le passage n'a pas changée n'est pas réécrite (octets et date identiques) ;
une page enrichie d'un fait, ou dont seuls les alias changent, l'est ; l'index et le graphe tirés des pages en mémoire
sont IDENTIQUES à ceux relus du disque ; le premier passage compacte l'historique et le note dans la télémétrie ; le
suivant, dans la semaine, ne recompacte pas ; passé sept jours, il recompacte."""
import importlib, json, os, shutil, subprocess, sys, tempfile, time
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
G = importlib.import_module(base + ".graphe")
TZ = ZoneInfo("Europe/Paris")
ENTETE = ["---", "type: raw", "date: {d}", "lang: fr", "ouvert_le: {d}T09:00:00+01:00", "---", "", "## Échanges", ""]


def lot(r, nom, d, lignes):
    (r / "raw" / nom).write_text("\n".join([l.format(d=d) for l in ENTETE] + lignes) + "\n", encoding="utf-8")
    ch = r / "raw" / ".chaine.jsonl"
    prec = "genese" if not ch.exists() else "x"
    with open(ch, "a", encoding="utf-8") as f:
        f.write(json.dumps({"fichier": nom, "sha256": "x", "precedent": prec}) + "\n")


def frag(noeud, fait, src, alias=None, nouveau=True):
    return {"noeud": noeud, "nouveau": nouveau, "type_noeud": "entite", "alias": {"fr": alias or [], "en": []},
            "section": "semantic", "fait": fait, "src": [src], "conf": 1.0, "speaker": "francis", "concepts": []}


REPONSES = []                                          # une réponse par passage, dans l'ordre
def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    return json.dumps({"fragments": REPONSES.pop(0), "concepts_nouveaux": {}}, ensure_ascii=False)


def passer(r):
    return C(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False).consolider()


def instantane(r):
    return {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in sorted((r / "pages").glob("*.md"))}


r = Path(tempfile.mkdtemp(prefix="touchees-")); (r / "raw").mkdir(); (r / "pages").mkdir()
(r / ".langue").write_text("fr\n", encoding="utf-8")

print("── 1. premier passage : trois pages, et l'historique compacté ──")
lot(r, "2026-11-20_01.md", "2026-11-20", ["[09:01 francis] Le garage Dupont est à Rocheval.",
                                         "[09:02 francis] Mon voisin Paul a un Kangoo.",
                                         "[09:03 francis] La carrosserie Martin ferme le samedi."])
REPONSES.append([frag("garage_dupont", "Le garage Dupont est à Rocheval", "raw/2026-11-20_01.md:10"),
                 frag("paul", "Paul, le voisin de Francis, a un Kangoo", "raw/2026-11-20_01.md:11"),
                 frag("carrosserie_martin", "La carrosserie Martin ferme le samedi", "raw/2026-11-20_01.md:12")])
rap = passer(r)
verif("trois pages créées", len(list((r / "pages").glob("*.md"))) == 3, str(rap.get("statut")))
tele = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
verif("le premier passage compacte et le note", (tele[-1].get("compactage") or {}).get("statut") == "ok", str(tele[-1].get("compactage")))
verif("le repère de compactage est posé", (r / ".git" / "exia-seed-compactage").exists())
vrac = subprocess.run(["git", "-C", str(r), "count-objects", "-v"], capture_output=True, text=True).stdout
verif("plus aucun objet en vrac après compactage", "count: 0" in vrac, vrac.replace("\n", " · ")[:120])

print("── 2. second passage : un fait sur une page, un alias sur une autre, la troisième intacte ──")
avant = instantane(r)
time.sleep(0.05)
lot(r, "2026-11-21_01.md", "2026-11-21", ["[10:01 francis] Le garage Dupont a six véhicules à réparer.",
                                         "[10:02 francis] Polo, c'est Paul, mon voisin : il a un Kangoo."])
REPONSES.append([frag("garage_dupont", "Le garage Dupont a six véhicules à réparer", "raw/2026-11-21_01.md:10", nouveau=False),
                 frag("paul", "Paul, le voisin de Francis, a un Kangoo", "raw/2026-11-21_01.md:11", alias=["Polo"], nouveau=False)])
rap = passer(r)                                        # le fait de Paul existe déjà : seul l'alias « Polo » est nouveau
tele = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
verif("aucun fragment refusé au second passage", not tele[-1]["rejets"], str(tele[-1]["rejets"]))
verif("un seul fait nouveau (le garage) : Paul n'a gagné qu'un alias", tele[-1]["faits_retenus"] == 1, str(tele[-1]["faits_retenus"]))
apres = instantane(r)
nom = {n: next(f for f in apres if n.replace("_", "") in f.replace("_", "").replace("-", "")) for n in ("garage_dupont", "paul", "carrosserie_martin")}
verif("la page enrichie d'un fait est réécrite", apres[nom["garage_dupont"]][0] != avant[nom["garage_dupont"]][0]
      and "six véhicules" in apres[nom["garage_dupont"]][0].decode())
verif("la page dont seuls les alias changent est réécrite", "Polo" in apres[nom["paul"]][0].decode())
verif("la page que le passage n'a pas touchée n'est PAS réécrite (octets et date identiques)",
      apres[nom["carrosserie_martin"]] == avant[nom["carrosserie_martin"]])

print("── 3. l'index et le graphe tirés des pages en mémoire = relus du disque ──")
index_passage = (r / "INDEX.md").read_bytes()
noeuds_passage = (r / "graphe" / "noeuds.json").read_bytes(); aretes_passage = (r / "graphe" / "aretes.json").read_bytes()
cons = C(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False)
cons._ecrire_index()                                   # sans argument : relu du disque, comme avant la 0.10.3
verif("INDEX.md identique à l'octet", (r / "INDEX.md").read_bytes() == index_passage)
G.calculer(r, implicites=("francis", "nexa"))           # sans argument : relu du disque
verif("graphe identique à l'octet (nœuds et arêtes)", (r / "graphe" / "noeuds.json").read_bytes() == noeuds_passage
      and (r / "graphe" / "aretes.json").read_bytes() == aretes_passage)
tele = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
verif("dans la semaine : pas de second compactage", "compactage" not in tele[-1], str(tele[-1].get("compactage")))

print("── 4. passé sept jours : l'historique se recompacte ──")
vieux = time.time() - 8 * 86400
os.utime(r / ".git" / "exia-seed-compactage", (vieux, vieux))
lot(r, "2026-11-29_01.md", "2026-11-29", ["[11:01 francis] La carrosserie Martin ouvre à 8 h."])
REPONSES.append([frag("carrosserie_martin", "La carrosserie Martin ouvre à 8 h", "raw/2026-11-29_01.md:10", nouveau=False)])
passer(r)
tele = [json.loads(l) for l in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
verif("le passage recompacte et le note", (tele[-1].get("compactage") or {}).get("statut") == "ok", str(tele[-1].get("compactage")))
verif("le repère avance", time.time() - (r / ".git" / "exia-seed-compactage").stat().st_mtime < 60)
journal = subprocess.run(["git", "-C", str(r), "log", "--oneline"], capture_output=True, text=True).stdout.splitlines()
verif("l'historique garde tous ses commits", len(journal) == 3, str(len(journal)))
fsck = subprocess.run(["git", "-C", str(r), "fsck", "--no-progress"], capture_output=True, text=True)
verif("l'historique est intègre (git fsck)", fsck.returncode == 0, fsck.stderr[:120])
shutil.rmtree(r)

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
