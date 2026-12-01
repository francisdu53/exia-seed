"""EXIA SEED 0.10.5 (format et algorithme de la seconde instance) — la chaîne des pages ne note que les pages changées ; le graphe et la télémétrie sortent de
l'historique git ; la garde de disque ; le bulletin vérifie la chaîne. Conteneur jetable, vrai chargeur.

Pourquoi : chaque ligne de `pages/.chaine.jsonl` notait TOUTES les pages et git recopiait le fichier entier à chaque
commit — une croissance au carré du nombre de passages (447 Mo bruts cumulés chez Nexa ; 1,6 Go avant compactage pour
2 129 pages et 202 passages chez la seconde instance). `graphe/aretes.json` aussi (198 Mo bruts cumulés chez Nexa).
Personne ne vérifiait la chaîne.
Ce qu'il promet, éprouvé ici : chaque ligne note les pages qui diffèrent de la ligne précédente (créées, complétées,
touchées à la main, retirées) ; l'état rejoué = les pages ; une ligne falsifiée se voit ; le cache se reconstruit et
reste hors de git ; l'ancien format et celui de la 0.10.4 restent valides ; graphe/ et telemetrie/ restent sur le disque mais
hors de git, y compris pour une mémoire existante (migration au premier commit) ; au-delà de la garde de disque, pas de
passage (noté) ; le bulletin affiche l'intégrité des pages et le disque."""
import hashlib, importlib, importlib.util, json, shutil, subprocess, sys, tempfile
from datetime import date, datetime, timedelta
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
CH = importlib.import_module(base + ".chaine")
sha256_fichier = importlib.import_module(base + ".util").sha256_fichier
PL = Path(importlib.import_module(base).__file__).parent
spec = importlib.util.spec_from_file_location("bulletin", PL / "outils" / "bulletin.py")
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)
TZ = ZoneInfo("Europe/Paris")
ENTETE = ["---", "type: raw", "date: {d}", "lang: fr", "ouvert_le: {d}T09:00:00+01:00", "---", "", "## Échanges", ""]
REPONSES = []


def lot(r, nom, d, lignes):
    (r / "raw" / nom).write_text("\n".join([l.format(d=d) for l in ENTETE] + lignes) + "\n", encoding="utf-8")
    with open(r / "raw" / ".chaine.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"fichier": nom, "sha256": "x", "precedent": "x"}) + "\n")


def frag(noeud, fait, src, nouveau=True):
    return {"noeud": noeud, "nouveau": nouveau, "type_noeud": "entite", "alias": {"fr": [], "en": []}, "section": "semantic",
            "fait": fait, "src": [src], "conf": 1.0, "speaker": "francis", "concepts": []}


def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    return json.dumps({"fragments": REPONSES.pop(0), "concepts_nouveaux": {}}, ensure_ascii=False)


def cons(r, **k):
    return C(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False, **k)


def lignes_chaine(r):
    return [json.loads(l) for l in (r / "pages" / ".chaine.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def suivis(r):
    return subprocess.run(["git", "-C", str(r), "ls-files"], capture_output=True, text=True).stdout.split()


def sur_disque(r):
    return {f.name: sha256_fichier(f) for f in (r / "pages").glob("*.md")}


def memoire():
    r = Path(tempfile.mkdtemp(prefix="chaine-")); (r / "raw").mkdir(); (r / "pages").mkdir()
    (r / ".langue").write_text("fr\n", encoding="utf-8")
    return r


print("── 1. une ligne = les pages changées (format de la seconde instance) ──")
r = memoire()
lot(r, "2026-11-20_01.md", "2026-11-20", ["[09:01 francis] Le garage Dupont est à Rocheval.",
                                         "[09:02 francis] Mon voisin Paul a un Kangoo.",
                                         "[09:03 francis] La carrosserie Martin ferme le samedi."])
REPONSES.append([frag("garage_dupont", "Le garage Dupont est à Rocheval", "raw/2026-11-20_01.md:10"),
                 frag("paul", "Paul, le voisin de Francis, a un Kangoo", "raw/2026-11-20_01.md:11"),
                 frag("carrosserie_martin", "La carrosserie Martin ferme le samedi", "raw/2026-11-20_01.md:12")])
cons(r).consolider()
l = lignes_chaine(r)
verif("première ligne : genese, les trois pages créées", len(l) == 1 and l[0]["precedent"] == "genese"
      and len(l[0]["modifiees"]) == 3 and l[0]["retirees"] == [], str(l))
lot(r, "2026-11-21_01.md", "2026-11-21", ["[10:01 francis] Le garage Dupont a six véhicules à réparer."])
REPONSES.append([frag("garage_dupont", "Le garage Dupont a six véhicules à réparer", "raw/2026-11-21_01.md:10", nouveau=False)])
cons(r).consolider()
l = lignes_chaine(r)
dupont = next(n for n in l[0]["modifiees"] if "dupont" in n)
verif("seconde ligne : seulement la page complétée", list(l[1]["modifiees"]) == [dupont] and l[1]["retirees"] == [],
      str(l[1]["modifiees"]))
verif("elle relie la précédente", l[1]["precedent"] == l[0]["empreinte"])
verif("une ligne reste petite", len(json.dumps(l[1])) < 600, f"{len(json.dumps(l[1]))} octets")
etat, intacte = CH.etat_chaine_pages(r / "pages")
verif("l'état rejoué = les pages du disque, chaîne intègre (API de la seconde instance)", intacte and etat == sur_disque(r))
CO = importlib.import_module(base + ".consolidation")
verif("mêmes noms que la seconde instance (consolidation.CACHE_CHAINE, etat_chaine_pages)",
      CO.CACHE_CHAINE == ".chaine-etat.json" and CO.etat_chaine_pages is CH.etat_chaine_pages)
verif("le bulletin la vérifie : intacte, trois pages", CH.verifier(r)["statut"] == "intacte" and CH.verifier(r)["pages"] == 3)

print("── 2. ce que la vérification voit ──")
page = next((r / "pages").glob("*paul*.md"))
page.write_text(page.read_text(encoding="utf-8") + "\n- Paul a vendu son Kangoo.\n", encoding="utf-8")
v = CH.verifier(r)
verif("une page touchée à la main : écart nommé jusqu'au passage suivant", v["statut"] == "ecarts" and v["ecarts"] == [page.name], str(v))
CH.chainer(r / "pages", "essai", datetime.now(TZ))
verif("le passage suivant la note comme modifiée (rien ne peut échapper à la chaîne)",
      list(lignes_chaine(r)[-1]["modifiees"]) == [page.name] and CH.verifier(r)["statut"] == "intacte")
page.rename(page.with_suffix(".bak"))
CH.chainer(r / "pages", "suppression", datetime.now(TZ))
verif("une page supprimée : notée retirée, chaîne juste", lignes_chaine(r)[-1]["retirees"] == [page.name]
      and CH.verifier(r)["statut"] == "intacte", str(lignes_chaine(r)[-1]))
page.with_suffix(".bak").rename(page)
CH.chainer(r / "pages", "retour", datetime.now(TZ))
chemin = r / "pages" / ".chaine.jsonl"
sauve = chemin.read_text(encoding="utf-8")
lignes = sauve.splitlines(); x = json.loads(lignes[1]); n = next(iter(x["modifiees"]))
x["modifiees"][n] = "sha256:" + "0" * 64                      # une empreinte réécrite dans le registre
lignes[1] = json.dumps(x, ensure_ascii=False); chemin.write_text("\n".join(lignes) + "\n", encoding="utf-8")
v = CH.verifier(r)
verif("une ligne falsifiée : chaîne rompue, ligne nommée", v["statut"] == "rompue" and v["ligne"] == 2, str(v))
chemin.write_text(sauve, encoding="utf-8")

print("── 3. le cache : reconstructible, hors de git ──")
(r / "pages" / CH.CACHE_CHAINE).unlink()
lot(r, "2026-11-22_01.md", "2026-11-22", ["[11:01 francis] La carrosserie Martin ouvre à 8 h."])
REPONSES.append([frag("carrosserie_martin", "La carrosserie Martin ouvre à 8 h", "raw/2026-11-22_01.md:10", nouveau=False)])
cons(r).consolider()
etat, intacte = CH.etat_chaine_pages(r / "pages")
verif("cache effacé : il se reconstruit, la chaîne reste juste", intacte and etat == sur_disque(r)
      and (r / "pages" / CH.CACHE_CHAINE).exists() and len(lignes_chaine(r)[-1]["modifiees"]) == 1, str(lignes_chaine(r)[-1]["modifiees"]))
verif("le cache n'est jamais dans l'historique", "pages/" + CH.CACHE_CHAINE not in suivis(r)
      and CH.CACHE_CHAINE in (r / ".gitignore").read_text(encoding="utf-8"))

print("── 3 bis. les anciennes chaînes restent comprises ──")
a = memoire()
for f in (r / "pages").glob("*.md"):
    shutil.copy(f, a / "pages" / f.name)
pages = {f.name: sha256_fichier(f) for f in sorted((a / "pages").glob("*.md"))}
e1 = "sha256:" + hashlib.sha256(json.dumps(["genese", pages], sort_keys=True).encode()).hexdigest()
v4 = {dupont: pages[dupont]}                                   # une ligne au format 0.10.4 (installé quelques heures)
e2 = "sha256:" + hashlib.sha256(json.dumps([e1, v4, "changees"], sort_keys=True).encode()).hexdigest()
(a / "pages" / ".chaine.jsonl").write_text(
    json.dumps({"lot": "ancien", "ts": "2026-11-20T23:55:00+01:00", "pages": pages, "precedent": "genese", "empreinte": e1}) + "\n"
    + json.dumps({"lot": "v4", "ts": "2026-11-26T22:00:00+01:00", "pages": v4, "precedent": e1, "empreinte": e2,
                  "complet": False}) + "\n", encoding="utf-8")
verif("ancien format puis 0.10.4 : intègre, état juste", CH.verifier(a)["statut"] == "intacte", str(CH.verifier(a)))
CH.chainer(a / "pages", "nouveau", datetime.now(TZ))
l = lignes_chaine(a)
verif("puis une ligne au nouveau format : rien n'a changé, chaîne toujours intègre", l[-1]["modifiees"] == {}
      and l[-1]["precedent"] == e2 and CH.verifier(a)["statut"] == "intacte", str(l[-1]))
shutil.rmtree(a)
print("── 4. graphe/ et telemetrie/ hors de git, toujours sur le disque ──")
s = suivis(r)
verif("ni graphe/ ni telemetrie/ dans l'historique", not any(x.startswith(("graphe/", "telemetrie/")) for x in s), str(s))
verif("ils sont sur le disque", (r / "graphe" / "aretes.json").exists() and (r / "telemetrie" / "consolidations.jsonl").exists())
verif("les pages, le brut et la chaîne y sont", any(x.startswith("pages/") for x in s) and any(x.startswith("raw/") for x in s)
      and "pages/.chaine.jsonl" in s)
shutil.rmtree(r)

print("── 5. une mémoire existante (graphe suivi par git) est migrée ──")
r = memoire()
lot(r, "2026-11-20_01.md", "2026-11-20", ["[09:01 francis] Le garage Dupont est à Rocheval."])
subprocess.run(["git", "-C", str(r), "init", "-q"])
(r / ".gitignore").write_text(".verrou*\n*.tmp\nraw/.etat.json\nraw/.dernier_tour.json\n", encoding="utf-8")   # comme avant
(r / "graphe").mkdir(); (r / "graphe" / "aretes.json").write_text("[]", encoding="utf-8")
(r / "telemetrie").mkdir(); (r / "telemetrie" / "consolidations.jsonl").write_text("", encoding="utf-8")
subprocess.run(["git", "-C", str(r), "add", "-A"]); subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t",
                                                                    "commit", "-q", "-m", "ancien"])
verif("avant : graphe/ suivi par git", "graphe/aretes.json" in suivis(r))
REPONSES.append([frag("garage_dupont", "Le garage Dupont est à Rocheval", "raw/2026-11-20_01.md:10")])
cons(r).consolider()
verif("après le premier commit : graphe/ et telemetrie/ ne sont plus suivis", not any(x.startswith(("graphe/", "telemetrie/"))
      for x in suivis(r)), str(suivis(r)))
verif("et restent sur le disque (le graphe recalculé)", json.loads((r / "graphe" / "aretes.json").read_text(encoding="utf-8")) is not None
      and (r / "telemetrie" / "consolidations.jsonl").stat().st_size > 0)
verif(".gitignore complété, l'existant gardé", all(x in (r / ".gitignore").read_text(encoding="utf-8").split()
      for x in (".verrou*", "graphe/", "telemetrie/")))
verif("l'historique garde les deux commits", len(subprocess.run(["git", "-C", str(r), "log", "--oneline"], capture_output=True,
                                                                text=True).stdout.splitlines()) == 2)
shutil.rmtree(r)

print("── 6. la garde de disque ──")
r = memoire()
lot(r, "2026-11-20_01.md", "2026-11-20", ["[09:01 francis] Le garage Dupont est à Rocheval."])
res = cons(r, garde_disque=1.0).consolider()                  # tout disque réel dépasse 1 %
verif("au-delà du seuil : pas de passage", res.get("statut") == "disque_plein" and not list((r / "pages").glob("*.md")), str(res))
tele = [json.loads(x) for x in (r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
verif("le passage refusé est noté (pour le bulletin)", tele[-1]["statut"] == "disque_plein" and tele[-1]["disque_pct"] > 1, str(tele[-1]))
REPONSES.append([frag("garage_dupont", "Le garage Dupont est à Rocheval", "raw/2026-11-20_01.md:10")])
res = cons(r).consolider()                                    # défaut 90 %
verif("sous le seuil : le brut en attente est consolidé, rien n'est perdu", res.get("statut") == "ok"
      and list((r / "pages").glob("*.md")), str(res.get("statut")))
RG = importlib.import_module(base + ".reglages")
verif("le réglage garde_disque n'accepte que 50 à 100", RG.valide("garde_disque", 90) and RG.valide("garde_disque", 50)
      and not RG.valide("garde_disque", 30) and not RG.valide("garde_disque", "90"))

print("── 7. le bulletin : intégrité des pages et disque ──")
out = {quoi: (niv, texte) for niv, quoi, texte in B.bulletin(r, date.today(), "francis", dict(B.SEUILS), "0.10.4")}
verif("intégrité des pages : vert", out.get("intégrité des pages", ("?",))[0] == "vert", str(out.get("intégrité des pages")))
verif("disque : affiché avec la place libre", "disque" in out and "Go libres" in out["disque"][1], str(out.get("disque")))
verif("après un passage normal, plus d'alerte « dernier passage »", "dernier passage" not in out, str(out.get("dernier passage")))
page = next((r / "pages").glob("*.md"))
page.write_text(page.read_text(encoding="utf-8") + "\n- ajout à la main\n", encoding="utf-8")
out = {quoi: (niv, texte) for niv, quoi, texte in B.bulletin(r, date.today(), "francis", dict(B.SEUILS), "0.10.4")}
verif("une page touchée à la main : rouge, page nommée", out["intégrité des pages"][0] == "rouge"
      and page.name in out["intégrité des pages"][1], str(out["intégrité des pages"]))
seuils = {**B.SEUILS, "disque_orange": 0.0, "disque_rouge": 0.5}
out = {quoi: (niv, texte) for niv, quoi, texte in B.bulletin(r, date.today(), "francis", seuils, "0.10.4")}
verif("disque au-delà du seuil rouge : rouge, la pause annoncée", out["disque"][0] == "rouge" and "pause" in out["disque"][1],
      str(out["disque"]))
shutil.rmtree(r)

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
