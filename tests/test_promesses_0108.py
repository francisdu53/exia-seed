"""EXIA SEED 0.10.8 — les promesses tenues (03/12/2026, audit du 02/12). Conteneur jetable, vrai chargeur, modèle factice.

1. Une note du registre n'est plus perdue : ignorée ou refusée, elle reste en attente ; en mode « 1 échange par passage » elle
   passe SEULE ; au 3e échec elle est « non retenue », raison gardée ; une note perdue avant 0.10.8 se remet en file.
2. Les secrets : « … est X » loin du mot-clé, le pluriel, la valeur à la ligne, le corps d'une clé privée, les liens à clé ;
   et les journaux du rappel et des recherches ne gardent plus le message en clair (ni une confidence annoncée).
3. « Oublie ce que je viens de dire » retire TOUT le tour précédent ; l'apostrophe « ’ » du téléphone est reconnue.
4. Une phrase ordinaire (« je ne garde pas la vieille voiture ») ne fait plus perdre le message ; les vraies consignes restent vues.
5. Une page à l'en-tête abîmé n'est plus écrasée ; le bulletin voit une chaîne du brut vidée, les notes et les pages abîmées."""
import importlib, importlib.util, json, shutil, sys, tempfile
from datetime import date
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
CO, IN, RG = (importlib.import_module(base + x) for x in (".consolidation", ".ingestion", ".registre"))
SE, CS, PG, RP, L = (importlib.import_module(base + x) for x in (".secrets", ".consignes", ".pages", ".rappel", ".langues"))
P = Path(importlib.import_module(base).__file__).parent
TZ = ZoneInfo("Europe/Paris"); REPONSES, VUS = [], []


def factice(messages):
    if "SOURCES" not in messages[-1]["content"]:
        return "{}"
    VUS.append(messages[-1]["content"])
    return json.dumps({"fragments": REPONSES.pop(0) if REPONSES else [], "concepts_nouveaux": {}}, ensure_ascii=False)


def memoire():
    r = Path(tempfile.mkdtemp(prefix="promesses-")); (r / "raw").mkdir(); (r / "pages").mkdir(); (r / ".langue").write_text("fr\n", encoding="utf-8")
    return r


def passer(r, **k):
    return CO.Consolidateur(r, TZ, factice, modele="essai", nom_agent="nexa", nom_utilisateur="francis", fiches=False, **k).consolider()


def frag(noeud, fait, src, section="semantic"):
    return {"noeud": noeud, "nouveau": True, "type_noeud": "concept", "alias": {"fr": [], "en": []}, "section": section, "fait": fait,
            "src": [src], "conf": 1.0, "speaker": "francis", "concepts": []}


print("── 1. les notes du registre ──")
r = memoire(); reg = RG.Registre(r, TZ)
b = IN.Brut(r, 10000, TZ, "nexa"); b.ecrire_tour("s", "francis", "Le garage Martin ouvre à 8 heures.", "Noté."); b.fermer("t")
i = reg.noter("Francis préfère les rendez-vous le matin.", source="outil:primary")
VUS.clear(); passer(r, par_echange=True)
verif("1 échange par passage : la note passe SEULE (aucune ligne du brut avec elle)", VUS and "registre:" in VUS[0] and "raw/" not in VUS[0].split("SOURCES")[-1], VUS[0][-200:] if VUS else "aucun appel")
verif("ignorée par le modèle : elle reste en attente (1 tentative)", [e["id"] for e in reg.en_attente()] == [i] and reg.tentatives(i) == 1)
passer(r, par_echange=True); passer(r, par_echange=True)
nr = reg.non_retenues()
verif("au 3e passage sans fait : « non retenue », avec sa raison, et plus en attente", len(nr) == 1 and "aucun fait" in nr[0].get("raison", "") and not reg.en_attente(), str(nr))
VUS.clear(); passer(r, par_echange=True)
verif("ensuite, les échanges reprennent leur cours", VUS and "raw/" in VUS[0].split("SOURCES")[-1])
reg.reprendre(i); REPONSES.append([frag("rendez_vous", "Francis préfère les rendez-vous le matin", f"registre:{i}", "procedural")]); passer(r, par_echange=True)
e = reg.etats()[i]
verif("remise en attente puis rangée : intégrée AVEC sa page", e.get("etat", "integre") == "integre" and e.get("page") == "rendez-vous.md", str(e))
j = reg.noter("Le devis 102 coûte 300 euros.", source="outil:primary")
REPONSES.append([frag("devis", "Le devis 102 coûte 900 euros", f"registre:{j}")]); passer(r, par_echange=True)
verif("fait refusé au contrôle : la raison du refus est gardée", "refusé au contrôle" in json.loads((r / "registre.tentatives.jsonl").read_text(encoding="utf-8").splitlines()[-1])["raison"])
k = reg.noter("Note perdue avant 0.10.8.", source="outil:primary"); reg.marquer_integre(k, "", "ancien")
verif("une note perdue avant 0.10.8 est vue « sans page », puis se remet en file", k in [x["id"] for x in reg.sans_page()] and (reg.reprendre(k) or k in [x["id"] for x in reg.en_attente()]))
shutil.rmtree(r)

print("── 2. les secrets ──")
for t, garde, fuite in [("Le mot de passe NAS est Ab12cD", "Le mot de passe NAS est", "Ab12cD"), ("mot de passe est Tango42, note : change-le", "mot de passe est", "Tango42"),
                        ("mot de passe :\nAb12cD", "mot de passe :", "Ab12cD"), ("Les mots de passe : abcd1234 et efgh5678", "Les mots de passe :", "abcd1234"),
                        ("passwords: hunter22", "passwords:", "hunter22"), ("-----BEGIN PRIVATE KEY-----\nMIIabcdef\n-----END PRIVATE KEY-----", "", "MIIabcdef"),
                        ("https://courses.exemple.fr/#key=AbCdEf123456", "#key=", "AbCdEf123456"), ("https://x.fr/a?token=ZZZZZZZZZZ&x=1", "&x=1", "ZZZZZZZZZZ")]:
    m, n = SE.masquer(t)
    verif(f"masqué : {t[:42]!r}", n >= 1 and fuite not in m and garde in m, repr(m))
for t in ("Le SIRET est 123 456 789 00012", "Le mot de passe du wifi est sur la box", "Il faut changer le mot de passe demain.", "La clé de la voiture est sur la table"):
    verif(f"laissé tel quel : {t!r}", SE.masquer(t) == (t, 0))
verif("le registre refuse « … mot de passe NAS est X »", SE.contient_secret("Le mot de passe NAS est Ab12cD"))
r = memoire()
verif("journal : le secret est masqué", "Ab12" not in RP.pour_journal(r, "Le mot de passe NAS : Ab12!cD", 300))
verif("journal : une confidence annoncée n'est pas écrite", "souci" not in RP.pour_journal(r, "Ne note pas ça : j'ai un souci de santé", 300))
verif("journal : un message ordinaire reste lisible", RP.pour_journal(r, "On prépare la liste de courses", 300) == "On prépare la liste de courses")
shutil.rmtree(r)

print("── 3. « oublie ce que je viens de dire » ──")
r = memoire(); b = IN.Brut(r, 10000, TZ, "nexa")
b.ecrire_tour("s", "francis", "Bonjour", "Bonjour")
b.ecrire_tour("s", "francis", "Un souci :\nje dois de l'argent à Martin\n2400 euros", "Je comprends.\nMartin attend 2400 euros.")
b.ecrire_tour("s", "francis", "oublie ce que je viens de dire", "D'accord.")
lot = next((r / "raw").glob("*_open.md")).read_text(encoding="utf-8").splitlines(); ret = [json.loads(l) for l in (r / "raw" / ".retraits.jsonl").read_text(encoding="utf-8").splitlines()]
vise = lot[ret[0]["lignes"][0] - 1:ret[0]["lignes"][1]]
verif("le retrait couvre les 5 lignes du tour, réponse comprise", len(vise) == 5 and vise[0].startswith("[") and "Martin attend" in vise[-1], str(ret[0]["lignes"]))
fr, en = L.masque("fr"), L.masque("en")
verif("« Efface ce que j’ai dit » (apostrophe du téléphone)", CS.detecter("Efface ce que j’ai dit", fr) == CS.RETRAIT_PRECEDENT)
verif("« N’écris pas ça »", CS.detecter("N’écris pas ça", fr) == CS.HORS_BRUT_ET_PRECEDENT)
shutil.rmtree(r)

print("── 4. les phrases ordinaires ne sont plus des consignes ; les vraies le restent ──")
for t in ("Je ne garde pas la vieille voiture, vends-la", "L'appli n'enregistre pas les devis", "Je ne note pas de différence", "Je ne retiens pas ça, c'est trop long",
          "Il ne garde pas ses factures", "Ne garde pas les tomates, prends des cerises ?"):
    verif(f"pas une consigne : {t!r}", CS.detecter(t, fr) == "", CS.detecter(t, fr))
for t, attendu in [("Ne note pas ça", CS.HORS_BRUT_ET_PRECEDENT), ("Ne note pas ça : j'ai un souci", CS.HORS_BRUT), ("Ne note pas, c'est personnel", CS.HORS_BRUT_ET_PRECEDENT),
                   ("Ne l'enregistre pas", CS.HORS_BRUT_ET_PRECEDENT), ("Hors mémoire : mon salaire", CS.HORS_BRUT), ("Ne garde pas ça en mémoire", CS.HORS_BRUT_ET_PRECEDENT),
                   ("Ne note pas ce message", CS.HORS_BRUT_ET_PRECEDENT), ("Oublie ce que je viens de dire", CS.RETRAIT_PRECEDENT), ("Efface ce que j'ai dit", CS.RETRAIT_PRECEDENT)]:
    verif(f"consigne vue : {t!r}", CS.detecter(t, fr) == attendu, CS.detecter(t, fr))
for t, attendu in [("I don't keep the car", ""), ("I don't remember that day", ""), ("I don't save money", ""), ("Don't save that", CS.HORS_BRUT_ET_PRECEDENT),
                   ("Don't note this: my salary", CS.HORS_BRUT), ("off the record, I'm tired", CS.HORS_BRUT_ET_PRECEDENT)]:
    verif(f"anglais : {t!r}", CS.detecter(t, en) == attendu, CS.detecter(t, en))

print("── 5. page abîmée, bulletin ──")
r = memoire()
(r / "pages" / "garage-martin.md").write_text("---\nnode: garage_martin\naliases: [\n---\n\n## Sémantique\n" + "".join(f"- Fait ancien {n} <!-- src:raw/x.md:{n} -->\n" for n in range(1, 6)), encoding="utf-8")
b = IN.Brut(r, 10000, TZ, "nexa"); b.ecrire_tour("s", "francis", "Le garage Martin a rappelé pour le devis.", "Noté."); b.fermer("t")
f0 = next((r / "raw").glob("20*.md")); n0 = 1 + next(k for k, l in enumerate(f0.read_text(encoding="utf-8").splitlines()) if "Le garage Martin a rappelé" in l)
REPONSES.append([frag("garage_martin", "Le garage Martin a rappelé Francis pour le devis", f"raw/{f0.name}:{n0}")]); passer(r)
t = (r / "pages" / "garage-martin.md").read_text(encoding="utf-8")
verif("les 5 faits anciens sont gardés, le nouveau ajouté", all(f"Fait ancien {n}" in t for n in range(1, 6)) and "rappelé" in t, t[-600:] + " | rejets " + str(json.loads((r / "telemetrie" / "consolidations.jsonl").read_text(encoding="utf-8").splitlines()[-1]).get("rejets")))
verif("une copie exacte de la page abîmée est mise de côté", len(list((r / "pages" / ".abimees").glob("garage-martin-*.md"))) == 1)
spec = importlib.util.spec_from_file_location("bulletin", P / "outils" / "bulletin.py"); B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)
out = {q: (n, x) for n, q, x in B.bulletin(r, date.today(), "francis", B.SEUILS, "0.10.8")}
verif("bulletin : la page abîmée est en rouge", out.get("pages abîmées", ("",))[0] == "rouge", str(out.get("pages abîmées")))
(r / "raw" / ".chaine.jsonl").write_text("", encoding="utf-8")
out = {q: (n, x) for n, q, x in B.bulletin(r, date.today(), "francis", B.SEUILS, "0.10.8")}
verif("bulletin : une chaîne du brut vidée n'est plus « intacte »", out["intégrité"][0] == "rouge" and "hors de la chaîne" in out["intégrité"][1], out["intégrité"][1])
reg = RG.Registre(r, TZ); z = reg.noter("Une note.", source="outil:primary"); reg.marquer_integre(z, "", "ancien")
out = {q: (n, x) for n, q, x in B.bulletin(r, date.today(), "francis", B.SEUILS, "0.10.8")}
verif("bulletin : les notes sans aucun fait sont signalées", out["notes"][0] == "orange" and "sans aucun fait" in out["notes"][1], out["notes"][1])
shutil.rmtree(r)
print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
