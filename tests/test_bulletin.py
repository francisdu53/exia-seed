"""EXIA SEED 0.10.1 — le bulletin de santé (outils/bulletin.py) mesure juste. Conteneur jetable ; mémoire fabriquée.

Ce qu'il promet, éprouvé ici : le taux de refus ne compte que le contrôle de citation ; les faits écartés parce qu'ils
ne reposent que sur des paroles de l'agent (règle 4) ont leur propre voyant (des informations que la mémoire ne garde
pas), avec ses seuils ; la raison écrite par
consolidation.py et celle que lit le bulletin restent le même texte ; la couverture ne compte que les mots de
l'utilisateur — une photo envoyée sans texte, sa question par défaut et le message cité en réponse ne comptent pas, mais
un vrai texte joint à une photo ou à une réponse compte."""
import importlib.util, json, sys
from datetime import date
from pathlib import Path
H = Path("/opt/data"); P = H / "plugins" / "exia_seed"; ok = ko = 0
def verif(nom, cond, detail=""):
    global ok, ko
    ok += bool(cond); ko += (not cond)
    print(f"  {'✓' if cond else '✗'} {nom}" + (f" — {detail}" if detail else ""))

spec = importlib.util.spec_from_file_location("bulletin", P / "outils" / "bulletin.py")
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)

print("── 1. la raison du refus « paroles de l'agent » est la même des deux côtés ──")
verif("consolidation.py écrit exactement la raison que le bulletin reconnaît",
      f'"{B.RAISON_AGENT}"' in (P / "consolidation.py").read_text(encoding="utf-8"))

print("── 2. les mots de l'utilisateur, sans les enveloppes d'Hermès ──")
verif("une photo sans texte : aucun mot", B.paroles("[1 image] What do you see in this image?\n[Image attached at: /opt/data/cache/images/img_1.jpg]").split() == [])
verif("deux photos sans texte : aucun mot", B.paroles("[2 images] What do you see in this image? [Image attached at: /x/a.jpg]").split() == [])
verif("une photo AVEC un texte : le texte reste",
      B.paroles("[1 image] Regarde la rayure sur l'aile avant gauche [Image attached at: /x/a.jpg]").split()
      == ["Regarde", "la", "rayure", "sur", "l'aile", "avant", "gauche"])
verif("une réponse : le message cité disparaît, la réponse reste",
      B.paroles('[Replying to: "Voici la liste\ndes rayons"]\nParfait, ajoute les tomates cerises').split()
      == ["Parfait,", "ajoute", "les", "tomates", "cerises"])
verif("un message ordinaire passe tel quel", B.paroles("On va préparer la liste de courses demain").split()
      == "On va préparer la liste de courses demain".split())

print("── 3. le bulletin d'une mémoire fabriquée ──")
M = H / "memoire"
(M / "raw").mkdir(parents=True, exist_ok=True); (M / "pages").mkdir(exist_ok=True); (M / "telemetrie").mkdir(exist_ok=True)
(M / "graphe").mkdir(exist_ok=True)
messages = ["On va préparer la liste de courses pour samedi midi avec Claire",           # cité → couvert
            "[1 image] What do you see in this image?",                                   # photo seule → ne compte pas
            "[Image attached at: /opt/data/cache/images/img_2.jpg]",
            '[Replying to: "Tu veux que je classe la liste par rayon et que je retire les doublons ?"]',
            "Oui",                                                                         # réponse courte → ne compte pas
            "Le garage de la rue des Lilas rappelle jeudi pour le devis du capot"]        # pas cité → non couvert
lignes = ["---", "type: raw", "date: 2026-11-20", "---", "", "## Échanges", "",
          f"[10:00 francis] {messages[0]}", "[10:01 nexa] Noté.", f"[10:02 francis] {messages[1]}", "", messages[2],
          "[10:03 nexa] Je vois une liste.", f"[10:04 francis] {messages[3]}", messages[4], "[10:05 nexa] C'est fait.",
          f"[10:06 francis] {messages[5]}", "[10:07 nexa] Je le note."]
(M / "raw" / "2026-11-20_01.md").write_text("\n".join(lignes) + "\n", encoding="utf-8")
(M / "raw" / ".consolide.jsonl").write_text(json.dumps({"fichier": "2026-11-20_01.md"}) + "\n", encoding="utf-8")
(M / "pages" / "courses.md").write_text("# Courses\n\n## Sémantique\n- On prépare les courses du samedi avec Claire. "
                                        "<!-- conf:1.0 src:raw/2026-11-20_01.md:8 dit_le:2026-11-20T10:00 -->\n", encoding="utf-8")
passages = [{"ts": "2026-11-20T23:55:00+01:00", "statut": "ok", "modele": "luna", "faits_retenus": 9, "fragments_rejetes": 6,
             "rejets": [{"fait": "x", "raison": B.RAISON_AGENT}] * 5 + [{"fait": "y", "raison": "nombre absent des sources : 53"}]}]
(M / "telemetrie" / "consolidations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in passages), encoding="utf-8")
(M / "graphe" / "rapport.json").write_text(json.dumps({"statut": "ok", "noeuds": 1, "faits": 1, "aretes": 0}), encoding="utf-8")
seuils = {**B.SEUILS, "messages_min": 1}
out = {quoi: (niv, texte) for niv, quoi, texte in B.bulletin(M, date(2026, 11, 21), "francis", seuils, "0.10.1")}
verif("couverture : 2 messages comptés (la photo seule et le « Oui » cité ne comptent pas), 1 couvert",
      "(1/2)" in out["couverture 7 j"][1], out["couverture 7 j"][1])
verif("refus : 1 au contrôle de citation sur 10 → 10 %, au vert", out["refus 7 j"] == ("vert", out["refus 7 j"][1])
      and out["refus 7 j"][1].startswith("10 % au contrôle de citation (1 refusés, 9 retenus"), str(out["refus 7 j"]))
A = "informations de l'agent non retenues 7 j"
verif("les 5 informations de l'agent non retenues ont leur propre voyant : 5 sur 15 = 33 %, rouge",
      out.get(A, ("", ""))[0] == "rouge" and out[A][1].startswith("33 % des faits proposés (5 sur 15)"), str(out.get(A)))
passages[0]["rejets"] = [{"fait": "y", "raison": "trop peu de mots en commun avec les sources (1/4)"}] * 6
(M / "telemetrie" / "consolidations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in passages), encoding="utf-8")
out = {quoi: (niv, texte) for niv, quoi, texte in B.bulletin(M, date(2026, 11, 21), "francis", seuils, "0.10.1")}
verif("de vraies erreurs de citation (6 sur 15 = 40 %) restent en rouge", out["refus 7 j"][0] == "rouge", str(out["refus 7 j"]))
verif("sans information de l'agent écartée, le voyant est vert à 0 %", out[A][0] == "vert" and out[A][1].startswith("0 %"), str(out.get(A)))

print(f"\n{ok} réussis · {ko} échoués")
sys.exit(1 if ko else 0)
