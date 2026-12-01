"""EXIA SEED 0.10.6 — outils/reclasser.py : ranger les faits d'une page fourre-tout dans les bons sujets.
Conteneur jetable ; le modèle est simulé.

Ce qu'il promet, éprouvé ici : le plan ne modifie rien ; un nom réservé proposé par le modèle est écarté puis le fait
est reproposé ; chaque fait est déplacé TEL QUEL (même ligne, mêmes métadonnées) vers un sujet existant ou nouveau ;
la page vidée est supprimée ; l'index, le graphe et la chaîne des pages suivent (chaîne intacte) ; un commit et une
ligne au journal ; relancer « appliquer » ne duplique rien."""
import importlib.util, json, shutil, subprocess, sys, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, "/opt/hermes")
ok = ko = 0
def verif(nom, cond, detail=""):
    global ok, ko
    ok += bool(cond); ko += (not cond)
    print(f"  {'✓' if cond else '✗'} {nom}" + (f" — {detail}" if detail else ""))

PL = Path("/opt/data/plugins/exia_seed")
spec = importlib.util.spec_from_file_location("reclasser", PL / "outils" / "reclasser.py")
R = importlib.util.module_from_spec(spec); spec.loader.exec_module(R)
from exia_seed import chaine as CH, pages as P                       # noqa: E402  (le même paquet que l'outil)

r = Path(tempfile.mkdtemp(prefix="reclasser-")); (r / "raw").mkdir(); (r / "pages").mkdir()
(r / ".langue").write_text("fr\n", encoding="utf-8")
(r / "raw" / "2026-11-29_01.md").write_text("\n".join(["---", "type: raw", "---", "", "## Échanges", "",
    "[19:01 francis] La Golf de chez Autoplus Rocheval est prête.", "[19:02 francis] J'ai acheté une clé USB de 64 Go.",
    "[19:03 francis] La clé USB servira à installer un système.", "[19:04 nexa] Je note la sauce à l'estragon."]) + "\n",
    encoding="utf-8")
L0 = "- La Golf est prête chez Autoplus Rocheval <!-- src:raw/2026-11-29_01.md:7 dit_le:2026-11-29T19:01 speaker:francis -->"
L1 = "- Francis a acheté une clé USB de 64 Go <!-- src:raw/2026-11-29_01.md:8 dit_le:2026-11-29T19:02 speaker:francis -->"
L2 = "- La clé USB servira à installer un système <!-- src:raw/2026-11-29_01.md:9 dit_le:2026-11-29T19:03 speaker:francis -->"
L3 = "- Selon Nexa : la sauce est à l'estragon <!-- src:raw/2026-11-29_01.md:10 dit_le:2026-11-29T19:04 speaker:nexa -->"
(r / "pages" / "autoplus-rocheval.md").write_text("---\nnode: autoplus_rocheval\nnode_type: entite\naliases:\n  fr:\n  - Autoplus Rocheval\n"
    "created: 2026-11-01\nupdated: 2026-11-01\n---\n\n## Semantic\n- Autoplus Rocheval est un client <!-- src:raw/x.md:1 -->\n", encoding="utf-8")
(r / "pages" / "nouveau.md").write_text("---\nnode: nouveau\nnode_type: concept\naliases:\n  fr:\n  - sauce pour poulet rôti\n"
    "  - clé USB de 64 Go\ncreated: 2026-11-18\nupdated: 2026-11-30\n---\n\n## Semantic\n" + "\n".join([L0, L1, L2]) + "\n\n## Episodic\n"
    + L3 + "\n", encoding="utf-8")
subprocess.run(["git", "-C", str(r), "init", "-q"]); subprocess.run(["git", "-C", str(r), "add", "-A"])
subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "avant"])
CH.chainer(r / "pages", "avant", __import__("datetime").datetime.now(ZoneInfo("Europe/Paris")))
avant = {f.name: f.read_bytes() for f in (r / "pages").glob("*.md")}

APPELS = []
def faux(messages):
    APPELS.append(messages[-1]["content"])
    if len(APPELS) == 1:                                 # premier lot : le fait 1 reçoit un nom réservé (écarté)
        return json.dumps({"affectations": [
            {"i": 0, "noeud": "autoplus_rocheval", "nouveau": False},
            {"i": 1, "noeud": "nouveau", "nouveau": True},
            {"i": 2, "noeud": "cle_usb", "nouveau": True, "type_noeud": "entite", "alias": {"fr": ["clé USB"], "en": ["USB stick"]}},
            {"i": 3, "noeud": "sauce_estragon", "nouveau": True, "type_noeud": "concept", "alias": {"fr": ["sauce à l'estragon"], "en": []}}]})
    return json.dumps({"affectations": [{"i": 1, "noeud": "cle_usb", "nouveau": False}]})

print("── 1. le plan ──")
p = R.plan(r, "nouveau", faux, "essai")
verif("le plan ne modifie rien", {f.name: f.read_bytes() for f in (r / "pages").glob("*.md")} == avant)
verif("le nom réservé est écarté puis le fait est reproposé (second tour)", len(APPELS) == 2 and "[1]" in APPELS[1]
      and not any(f["noeud"] == "nouveau" for f in p["faits"]), str([f["noeud"] for f in p["faits"]]))
verif("4 faits rangés : 1 vers un sujet existant, 3 vers 2 sujets nouveaux", len(p["faits"]) == 4 and not p["non_classes"]
      and sorted(p["nouveaux_sujets"]) == ["cle_usb", "sauce_estragon"], str(p["nouveaux_sujets"]))
verif("le second tour voit les sujets nouveaux du premier (même nom réutilisé)", "cle_usb" in APPELS[1])
verif("la phrase d'origine accompagne le fait", "installer un système" in APPELS[0] and "source" in APPELS[0])

print("── 2. appliquer ──")
res = R.appliquer(r, p, ZoneInfo("Europe/Paris"))
verif("4 faits déplacés, la page « nouveau » supprimée", res["deplaces"] == 4 and res["page_supprimee"]
      and not (r / "pages" / "nouveau.md").exists(), str(res))
autoplus = (r / "pages" / "autoplus-rocheval.md").read_text(encoding="utf-8")
usb = (r / "pages" / "cle-usb.md").read_text(encoding="utf-8")
sauce = (r / "pages" / "sauce-estragon.md").read_text(encoding="utf-8")
verif("chaque fait arrive TEL QUEL (ligne et métadonnées identiques)", L0 in autoplus and L1 in usb and L2 in usb and L3 in sauce)
verif("la section d'origine est gardée (« Selon Nexa » en épisodique)",
      L3 in P.Page.charger(r / "pages" / "sauce-estragon.md").sections.get("episodic", []))
verif("le sujet nouveau porte ses alias et son type", "clé USB" in usb and "node_type: entite" in usb)
verif("le sujet existant garde ce qu'il avait", "Autoplus Rocheval est un client" in autoplus)
verif("la chaîne des pages est intacte et décrit les pages réelles", CH.verifier(r)["statut"] == "intacte", str(CH.verifier(r)))
idx = (r / "INDEX.md").read_text(encoding="utf-8")
verif("l'index liste les nouveaux sujets et plus « nouveau »", "cle_usb" in idx and "| nouveau" not in idx and "nouveau |" not in idx)
verif("le graphe est recalculé", (r / "graphe" / "noeuds.json").exists() and "cle_usb" in (r / "graphe" / "noeuds.json").read_text(encoding="utf-8"))
log = subprocess.run(["git", "-C", str(r), "log", "--oneline"], capture_output=True, text=True).stdout
verif("un commit et une ligne au journal", "reclassement" in log and "reclassement" in (r / "log.md").read_text(encoding="utf-8"))

print("── 3. relancer ne duplique rien ──")
(r / "pages" / "nouveau.md").write_text("---\nnode: nouveau\nnode_type: concept\naliases: {}\n---\n\n## Semantic\n" + L1 + "\n", encoding="utf-8")
res2 = R.appliquer(r, p, ZoneInfo("Europe/Paris"))
verif("un fait déjà présent dans sa cible n'y est pas recopié", (r / "pages" / "cle-usb.md").read_text(encoding="utf-8").count(L1) == 1, str(res2))
verif("les faits déjà déplacés sont comptés « absents »", res2["absents"] == 3 and res2["deplaces"] == 1, str(res2))
shutil.rmtree(r)

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
