#!/usr/bin/env python3
"""Bulletin de santé de la mémoire — DÉTERMINISTE, LECTURE SEULE, aucun appel de modèle (14/11/2026).

Pourquoi : Luna consolidait chez Nexa depuis le 09/11 avec une couverture tombée à 66 % (82 % avec Astra) et les
compteurs du jour ne s'écrivaient plus — personne ne l'a vu pendant cinq jours. Ce bulletin lit les journaux que la
mémoire tient déjà et compare chaque mesure à un seuil. Les seuils sont ceux de l'utilisateur (`bulletin_seuils`).

SILENCIEUX quand tout est vert (un cron sans sortie ne notifie personne) ; une alerte orange ou rouge est imprimée,
donc livrée. `--complet` imprime toujours le bulletin entier (le lundi, ou à la main).

    python3 /opt/data/plugins/exia_seed/outils/bulletin.py              # le cron du matin
    python3 /opt/data/plugins/exia_seed/outils/bulletin.py --complet    # tout, même vert
    python3 bulletin.py --complet --memoire /chemin/vers/memoire --utilisateur francis --jour 2026-11-14   # sur une copie

0.10.1 (24/11/2026) — deux mesures corrigées, qui sonnaient l'alarme pour rien (bulletin du 24/11 : refus 31 %, couverture
73 %) mêlait deux choses. 62 des 78 refus de la semaine n'étaient pas des erreurs du consolidateur mais des faits qui ne
reposent que sur des paroles de l'agent (règle 4) — et ce sont de VRAIES informations perdues (une facture préparée, un
rendez-vous et ses rappels, des décisions d'installation), d'où un voyant à part entière : « informations de l'agent non
retenues ». Le taux de refus ne compte plus que le contrôle de citation (la qualité du consolidateur). La couverture ne
compte que les mots de l'utilisateur : 16 des 36 messages « non retenus » n'étaient que des photos (sans la photo, sa
question par défaut « What do you see in this image? », ni le message cité en réponse).
"""
import argparse
import fcntl
import hashlib
import json
import re
import shutil
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

# Seuils proposés (14/11/2026) — c'est l'utilisateur qui les fixe, dans config.yaml : memory.exia_seed.bulletin_seuils
SEUILS = {
    "couverture_orange": 75.0,     # % de ses messages (≥ 6 mots) cités par au moins un fait, sur 7 jours
    "couverture_rouge": 65.0,
    "rejets_orange": 15.0,         # % des faits proposés refusés au contrôle de citation, sur 7 jours
    "rejets_rouge": 25.0,
    "agent_orange": 10.0,          # % des faits proposés écartés parce qu'ils ne reposent que sur des paroles de l'agent
    "agent_rouge": 20.0,           # (des informations que la mémoire n'a pas gardées), sur 7 jours
    "messages_min": 10,            # en dessous, couverture et rejets sont affichés mais ne déclenchent rien
    "disque_orange": 85.0,         # 0.10.4 : % du disque occupé (la consolidation se met en pause à garde_disque, 90)
    "disque_rouge": 90.0,
    "attente_heures": 2,           # un lot fermé et pas consolidé depuis plus longtemps : rouge
}
ENTETE = re.compile(r"^\[(\d\d:\d\d) ([a-z_]+)\] ?(.*)$")
SRC = re.compile(r"<!--.*?src:(\S+)")
REF = re.compile(r"raw/([^:]+):(\d+)(?:-(\d+))?")
# La raison exacte écrite par consolidation.py quand un fait ne repose que sur des paroles de l'agent (règle 4) : pas une
# erreur du consolidateur, mais une information que la mémoire ne garde pas (tests/test_bulletin.py vérifie que les deux
# textes restent identiques).
RAISON_AGENT = "repose seulement sur des paroles de l'agent"
# Enveloppes d'Hermès dans un message de l'utilisateur : le message cité en réponse, la photo (et sa question par défaut
# quand l'utilisateur n'a rien écrit), le chemin de la pièce jointe. Ce ne sont pas ses mots.
ENVELOPPES = (re.compile(r'\[Replying to: ".*?"\]', re.S), re.compile(r"\[\d+ images?\]\s*(?:What do you see in (?:this|these) images?\?)?"),
              re.compile(r"\[Image attached at: [^\]]*\]"))


def paroles(texte: str) -> str:
    """Les mots de l'utilisateur dans un message, sans les enveloppes d'Hermès."""
    for e in ENVELOPPES:
        texte = e.sub(" ", texte)
    return texte


def jsonl(chemin: Path):
    if not chemin.exists():
        return []
    sortie = []
    for l in chemin.read_text(encoding="utf-8").splitlines():
        try:
            sortie.append(json.loads(l))
        except ValueError:
            pass
    return sortie


def reglages():
    """Les réglages d'EXIA SEED quand on tourne chez l'agent ; des défauts sinon (copie, banc)."""
    try:
        sys.path.insert(0, "/opt/hermes")
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from exia_seed import config as _config
        from hermes_cli.config import load_config
        r = _config.charger()
        bloc = ((load_config() or {}).get("memory") or {}).get("exia_seed") or {}
        r["bulletin_seuils"] = bloc.get("bulletin_seuils") or {}
        from hermes_constants import get_hermes_home
        r["_memoire"] = str(Path(get_hermes_home()) / r["dossier"])
        return r
    except Exception:
        return {"nom_utilisateur": "", "bulletin_seuils": {}, "fuseau": "Europe/Paris"}


def chaine(raw: Path):
    """Le registre d'intégrité : chaque lot fermé a son empreinte et celle du précédent. Renvoie la liste des défauts."""
    defauts, precedent = [], "genese"
    for x in jsonl(raw / ".chaine.jsonl"):
        f = raw / x.get("fichier", "")
        if x.get("precedent") != precedent:
            defauts.append(f"{x.get('fichier')} : maillon précédent incorrect")
        if not f.exists():
            defauts.append(f"{x.get('fichier')} : fichier absent")
        elif "sha256:" + hashlib.sha256(f.read_bytes()).hexdigest() != x.get("sha256"):
            defauts.append(f"{x.get('fichier')} : contenu modifié après fermeture")
        precedent = x.get("sha256")
    # 0.10.8 (audit du 02/12) : une chaîne vidée ou tronquée en fin restait « intacte » — on compare aussi au DOSSIER :
    # tout lot fermé sur le disque doit y avoir son maillon.
    inscrits = {x.get("fichier") for x in jsonl(raw / ".chaine.jsonl")}
    hors = sorted(f.name for f in raw.glob("20*.md") if not f.name.endswith("_open.md") and f.name not in inscrits)
    if hors:
        defauts.append(f"{len(hors)} lot(s) fermé(s) hors de la chaîne : {', '.join(hors[:3])}")
    return defauts


def integrite_pages(mem: Path):
    """(niveau, indicateur, texte) de la chaîne des pages (`chaine.py`)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import chaine as _chaine
    try:
        with open(mem / ".verrou-consolidation", "a+") as verrou:
            for _ in range(60):                        # une consolidation en cours : on attend au plus une minute
                try:
                    fcntl.flock(verrou, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(1)
            else:
                return ("info", "intégrité des pages", "vérification remise : une consolidation était en cours")
            v = _chaine.verifier(mem)
    except OSError as e:
        return ("orange", "intégrité des pages", f"vérification impossible : {e}"[:160])
    if v["statut"] == "absente":
        return ("info", "intégrité des pages", "pas encore de chaîne (aucune page écrite)")
    if v["statut"] == "rompue":
        return ("rouge", "intégrité des pages", f"chaîne rompue à la ligne {v['ligne']} : une ligne a été modifiée")
    if v["statut"] == "ecarts":
        e = v["ecarts"]
        return ("rouge", "intégrité des pages", f"{len(e)} page(s) modifiée(s) hors consolidation : "
                                                f"{', '.join(e[:3])}" + (f" (+{len(e) - 3})" if len(e) > 3 else ""))
    return ("vert", "intégrité des pages", f"{v['pages']} pages conformes à la chaîne ({v['lignes']} lignes)")


def couverture(mem: Path, utilisateur: str, jours: set, consolides: set):
    """Messages de l'utilisateur (≥ 6 mots) des lots CONSOLIDÉS de ces jours, et combien sont cités par un fait."""
    cites = set()
    for p in (mem / "pages").glob("*.md"):
        for l in p.read_text(encoding="utf-8").splitlines():
            s = SRC.search(l)
            for ref in (s.group(1).split(",") if s else []):
                r = REF.search(ref)
                if r:
                    cites |= {(r.group(1), k) for k in range(int(r.group(2)), int(r.group(3) or r.group(2)) + 1)}
    total = couverts = 0
    for f in sorted((mem / "raw").glob("20*.md")):
        if f.name[:10] not in jours or f.name not in consolides:
            continue
        courant = None
        lignes = f.read_text(encoding="utf-8").splitlines() + ["[00:00 fin]"]
        for n, l in enumerate(lignes, 1):
            m = ENTETE.match(l)
            if m:
                if courant and len(paroles(courant[2]).split()) >= 6:
                    total += 1
                    couverts += any((f.name, k) in cites for k in range(courant[0], courant[1] + 1))
                courant = [n, n, m.group(3)] if m.group(2) == utilisateur else None
            elif courant is not None and l.strip() and not l.startswith(("<!--", "#", "---")):
                courant[1] = n; courant[2] += "\n" + l.strip()
    return total, couverts


def bulletin(mem: Path, jour: date, utilisateur: str, seuils: dict, version: str):
    """[(niveau, indicateur, texte)] — niveau : vert, orange, rouge, info."""
    out = []
    raw = mem / "raw"
    hier = jour - timedelta(days=1)
    fenetre = {(jour - timedelta(days=k)).isoformat() for k in range(1, 8)}
    # 1. intégrité du brut
    d = chaine(raw)
    out.append(("rouge", "intégrité", "; ".join(d[:3]) + (f" (+{len(d) - 3})" if len(d) > 3 else ""))
               if d else ("vert", "intégrité", f"{len(jsonl(raw / '.chaine.jsonl'))} lots fermés, chaîne intacte"))
    # 1 bis. intégrité des pages (0.10.4) : la chaîne rejouée décrit-elle les pages réelles ? Sous le verrou de la
    # consolidation, en lecture partagée, pour ne pas lire une page en cours d'écriture.
    out.append(integrite_pages(mem))
    # 1 ter. le disque (0.10.4) : au-delà de garde_disque (90 %), la consolidation se met en pause
    u = shutil.disk_usage(mem)
    occ = 100.0 * u.used / u.total if u.total else 0.0
    out.append(("rouge" if occ >= seuils["disque_rouge"] else "orange" if occ >= seuils["disque_orange"] else "vert",
                "disque", f"{occ:.0f} % occupé, {u.free / 2**30:.1f} Go libres"
                          + (" — la consolidation est en pause au-delà de 90 %" if occ >= seuils["disque_rouge"] else "")))
    # 2. lots en attente
    consolides = {x.get("fichier") for x in jsonl(raw / ".consolide.jsonl")}
    attente = [x for x in jsonl(raw / ".chaine.jsonl") if x.get("fichier") not in consolides]
    vieux = []
    for x in attente:
        try:
            age = datetime.now().astimezone() - datetime.fromisoformat(x["ferme_le"])
            if age.total_seconds() > 3600 * seuils["attente_heures"]:
                vieux.append(x["fichier"])
        except (KeyError, ValueError):
            vieux.append(x.get("fichier"))
    out.append(("rouge", "consolidation", f"{len(vieux)} lot(s) fermé(s) jamais consolidé(s) : {', '.join(vieux[:3])}")
               if vieux else ("vert", "consolidation", f"aucun lot en retard ({len(attente)} en cours)"))
    # 2 bis. notes du registre (0.10.8) : en attente, non retenues après 3 passages, ou perdues avant la 0.10.8
    etats = {}
    for x in jsonl(mem / "registre.integre.jsonl"):
        if isinstance(x, dict) and x.get("id"):
            etats[x["id"]] = x
    ids = re.findall(r"^## \S+ \S+ — (\S+) · ", (mem / "registre.md").read_text(encoding="utf-8"), re.M) if (mem / "registre.md").exists() else []
    en_att = [i for i in ids if i not in etats or etats[i].get("etat") == "a_reprendre"]
    non_ret = [x for x in etats.values() if x.get("etat") == "non_retenue"]
    sans_page = [x for x in etats.values() if x.get("etat", "integre") == "integre" and not x.get("page")]
    if non_ret or sans_page:
        out.append(("orange", "notes", f"{len(non_ret)} note(s) non retenue(s) après 3 passages, {len(sans_page)} marquée(s) "
                                       f"intégrée(s) sans aucun fait (avant 0.10.8) ; {len(en_att)} en attente — voir outils/reprendre_notes.py"))
    else:
        out.append(("vert", "notes", f"{len(ids) - len(en_att)} note(s) rangée(s), {len(en_att)} en attente"))
    # 2 ter. pages abîmées mises de côté (0.10.8) : lues en mode dégradé, à réparer à la main
    abimees = sorted(f.name for f in (mem / "pages" / ".abimees").glob("*.md")) if (mem / "pages" / ".abimees").exists() else []
    if abimees:
        out.append(("rouge", "pages abîmées", f"{len(abimees)} copie(s) dans pages/.abimees (en-tête illisible, alias et fiche à "
                                              f"réparer) : {', '.join(abimees[:3])}"))
    # 3. dernière consolidation, rejets sur 7 jours
    passages = [x for x in jsonl(mem / "telemetrie" / "consolidations.jsonl") if str(x.get("ts", ""))[:10] in fenetre]
    if passages and passages[-1].get("statut") not in ("ok", "vide", "rien"):
        out.append(("rouge", "dernier passage", f"statut « {passages[-1].get('statut')} » le {passages[-1].get('ts', '')[:16]}"))
    retenus = sum(x.get("faits_retenus") or 0 for x in passages)
    agent = sum(1 for x in passages for r in (x.get("rejets") or []) if r.get("raison") == RAISON_AGENT)
    rejetes = sum(x.get("fragments_rejetes") or 0 for x in passages) - agent      # le contrôle de citation seul
    modeles = sorted({x.get("modele") for x in passages if x.get("modele")})
    # 4. couverture sur 7 jours
    total, couverts = couverture(mem, utilisateur, fenetre, consolides)
    if total < seuils["messages_min"]:
        out.append(("info", "couverture 7 j", f"{couverts}/{total} messages — trop peu pour juger"))
    else:
        c = 100 * couverts / total
        niv = "rouge" if c < seuils["couverture_rouge"] else "orange" if c < seuils["couverture_orange"] else "vert"
        out.append((niv, "couverture 7 j", f"{c:.0f} % de tes messages retenus ({couverts}/{total}), seuil {seuils['couverture_orange']:.0f} %"))
    if retenus + rejetes:
        t = 100 * rejetes / (retenus + rejetes)
        niv = ("info" if total < seuils["messages_min"] else
               "rouge" if t > seuils["rejets_rouge"] else "orange" if t > seuils["rejets_orange"] else "vert")
        out.append((niv, "refus 7 j", f"{t:.0f} % au contrôle de citation ({rejetes} refusés, {retenus} retenus ; "
                                      f"{len(passages)} passages, {', '.join(modeles) or '?'})"))
    signes = sum(x.get("faits_agent_signes") or 0 for x in passages)           # 0.10.2 : paroles_agent: signer
    if signes:
        out.append(("info", "faits de l'agent gardés 7 j", f"{signes} fait(s) signé(s) « Selon <agent> » "
                                                          f"(paroles de l'agent, contrôlées comme les autres)"))
    if retenus + rejetes + agent:
        a = 100 * agent / (retenus + rejetes + agent)
        niv = ("info" if total < seuils["messages_min"] else
               "rouge" if a > seuils["agent_rouge"] else "orange" if a > seuils["agent_orange"] else "vert")
        out.append((niv, "informations de l'agent non retenues 7 j",
                    f"{a:.0f} % des faits proposés ({agent} sur {retenus + rejetes + agent}) : ils ne reposent que sur des "
                    f"paroles de l'agent, jamais confirmées par l'utilisateur"))
    # 5. compteurs de la veille : s'il y a eu des échanges hier, le fichier du jour doit exister
    ecrit_hier = any(f.name.startswith(hier.isoformat()) for f in raw.glob("20*.md"))
    tele = mem / "telemetrie" / f"{hier.isoformat()}.json"
    if ecrit_hier and not tele.exists():
        out.append(("orange", "compteurs", f"pas de compteurs pour le {hier.isoformat()} alors qu'il y a eu des échanges"))
    elif tele.exists():
        t = json.loads(tele.read_text(encoding="utf-8"))
        niv = "orange" if t.get("erreurs") else "vert"
        out.append((niv, "compteurs", f"hier : {t.get('tours_ecrits', 0)} tours écrits, {t.get('erreurs', 0)} erreur(s), "
                                      f"{t.get('secrets_refuses', 0)} secret(s) refusé(s), {t.get('retraits', 0)} retrait(s)"))
    # 6. souvenirs qui remontent (phase 2) : échecs d'hier
    rappels = jsonl(mem / "rappel" / f"{hier.isoformat()}.jsonl")
    echecs = sum(1 for x in rappels if x.get("statut") == "echec")
    if rappels:
        out.append(("orange" if echecs else "vert", "rappel", f"hier : {len(rappels)} recherches de souvenirs, {echecs} échec(s)"))
    # 7. le graphe
    try:
        g = json.loads((mem / "graphe" / "rapport.json").read_text(encoding="utf-8"))
        niv = "rouge" if g.get("statut") not in ("ok", None) else "orange" if g.get("alerte") else "vert"
        out.append((niv, "graphe", g.get("alerte") or f"{g.get('noeuds')} nœuds, {g.get('faits')} faits, {g.get('aretes')} liens"))
    except (OSError, ValueError):
        out.append(("orange", "graphe", "rapport du graphe illisible"))
    out.append(("info", "version", version or "?"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--complet", action="store_true", help="imprimer tout le bulletin, même vert")
    ap.add_argument("--memoire", help="dossier de la mémoire (défaut : celui de l'agent)")
    ap.add_argument("--jour", help="AAAA-MM-JJ : le bulletin de ce matin-là (défaut : aujourd'hui)")
    ap.add_argument("--utilisateur", help="étiquette de l'utilisateur dans le brut (défaut : nom_utilisateur des réglages)")
    a = ap.parse_args()
    r = reglages()
    mem = Path(a.memoire or r.get("_memoire") or "/opt/data/memoire")
    seuils = {**SEUILS, **{k: v for k, v in (r.get("bulletin_seuils") or {}).items() if k in SEUILS}}
    try:
        version = re.search(r"^version:\s*(\S+)", (Path(__file__).resolve().parents[1] / "plugin.yaml").read_text(encoding="utf-8"), re.M).group(1)
    except (OSError, AttributeError):
        version = ""
    jour = date.fromisoformat(a.jour) if a.jour else date.today()
    lignes = bulletin(mem, jour, (a.utilisateur or r.get("nom_utilisateur") or "").lower(), seuils, version)
    alerte = [x for x in lignes if x[0] in ("orange", "rouge")]
    if not alerte and not a.complet:
        return 0
    pastille = {"vert": "🟢", "orange": "🟠", "rouge": "🔴", "info": "·"}
    titre = "🔴 Mémoire : à regarder" if any(x[0] == "rouge" for x in alerte) else "🟠 Mémoire : à surveiller" if alerte else "🟢 Mémoire : tout va bien"
    print(f"{titre} — bulletin du {jour.strftime('%d/%m/%Y')}")
    for niv, quoi, texte in (lignes if a.complet else alerte):
        print(f"{pastille[niv]} {quoi} : {texte}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
