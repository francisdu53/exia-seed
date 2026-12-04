"""La consolidation — le brut et le registre deviennent des pages (spec §6.2).

UN appel au modèle par lot. Tout le reste est déterministe : sélection des sources, contrôle de
citation, écriture des pages, index, journal, chaîne d'intégrité, git.

    lots de brut fermés + entrées du registre en attente
        │
        ├─ sources numérotées : raw/2026-09-22_01.md:12  |  registre:7807d69e
        ├─ nœuds existants (nom, type, alias) — pour que le modèle réutilise au lieu de dupliquer
        │
        ▼  1 appel LLM (effort bas) → JSON { fragments: [...] }
        │
        ├─ CONTRÔLE DE CITATION (zéro LLM) — un fragment est REJETÉ si :
        │     · il ne cite aucune source, ou une source qu'on ne lui a pas donnée
        │     · un NOMBRE du fait est absent des lignes citées   (un tarif ne s'invente pas)
        │     · un NOM PROPRE du fait est absent des lignes citées
        │     · il ne partage pas assez de mots pleins avec ses sources
        │     · il ne repose QUE sur des paroles de l'agent (jamais confirmées par l'utilisateur) — sauf avec
        │       `paroles_agent: signer` (0.10.2) : gardé, signé « Selon <agent> : », contrôlé comme les autres
        │
        ├─ pages : création ou complément, idempotent (un fait déjà présent n'est pas redoublé)
        ├─ raw/.consolide.jsonl · registre.integre.jsonl   (ajout seul)
        ├─ INDEX.md (régénéré) · log.md (ajout seul) · pages/.chaine.jsonl · git commit
        └─ telemetrie/consolidations.jsonl : une ligne par passage

Un seul écrivain : un verrou non bloquant empêche deux consolidations simultanées.
"""
from __future__ import annotations

import fcntl
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import chaine as _chaine
from .chaine import CACHE_CHAINE, etat_chaine_pages  # noqa: F401 — API de la seconde instance
from . import pages as _pages
from . import fiches as _fiches
from . import temps as _temps
from .ingestion import QUI_AVIS
from . import registre as _registre
from .registre import Registre
from .util import ajouter_ligne_jsonl, estimer_tokens, maintenant

AppelLLM = Callable[[List[Dict[str, str]]], str]

# 0.10.6 (01/12/2026) : des mots qui ne nomment jamais un sujet. Luna a parfois écrit "noeud": "nouveau" au lieu de
# "nouveau": true ; chez Nexa, une page « nouveau » a ainsi accumulé 117 faits sans rapport et 206 alias du 18 au 30/11.
NOEUDS_RESERVES = frozenset({"nouveau", "nouveaux", "nouvelle", "new", "noeud", "node", "sujet", "subject", "type_noeud",
                             "true", "false", "null", "none", "inconnu", "unknown", "existant", "existing"})
GIT_IGNORE = (".verrou*", "*.tmp", "raw/.etat.json", "raw/.dernier_tour.json", "graphe/", "telemetrie/",
              _chaine.CACHE_CHAINE)                    # 0.10.5 : le cache de la chaîne, reconstructible
COMPACTAGE_JOURS = 7              # 0.10.3 : l'historique git de la mémoire se compacte une fois par semaine
INDEX_FICHE = 110                # caractères de fiche dans INDEX.md : l'index reste à sa taille, la page a le reste
SECTIONS_VALIDES = set(_pages.CLES)
# Mots vides, mots de rôle, séparateur de milliers, consigne au modèle : dans le masque de langue de la
# mémoire (docs/10, `langues/`). Aucune donnée linguistique ici.


def _m(m):
    if m is not None:
        return m
    from . import langues
    return langues.masque(langues.DEFAUT)


# ── outils de texte ─────────────────────────────────────────────────────────
def _mots_pleins(texte: str, m=None) -> List[str]:
    m = _m(m)
    texte = m.re_milliers.sub("", texte or "")          # « 1 200 » est un mot, pas deux (R3, 27/09)
    return [x for x in re.findall(r"[a-zà-ÿ0-9]+", texte.lower())
            if (x.isdigit() or len(x) >= 3) and x not in m.mots_vides]


def _nombres(texte: str, m=None) -> List[str]:
    """Les nombres d'un texte, séparateurs de milliers retirés : « 12 345 € » et « 12345€ » donnent
    tous deux 12345. Défaut trouvé le 27/09 (revue des rejets) : le modèle écrit « 12 345 € » quand
    Francis a écrit « 12345€ » — le contrôle voyait « 38 » et « 512 », et rejetait un fait VRAI."""
    return re.findall(r"\d+(?:[.,]\d+)?", _m(m).re_milliers.sub("", texte or ""))


def _noms_propres(texte: str) -> List[str]:
    """Mots à majuscule hors début de phrase — prénoms, marques, villes."""
    noms = []
    for phrase in re.split(r"(?<=[.!?:;])\s+", (texte or "").strip()):
        mots = re.findall(r"[A-ZÀ-Ý][a-zà-ÿA-ZÀ-Ý-]{2,}", phrase)
        premier = re.match(r"\W*([A-ZÀ-Ý][a-zà-ÿA-ZÀ-Ý-]{2,})", phrase)
        if premier and mots and mots[0] == premier.group(1):
            mots = mots[1:]
        noms.extend(mots)
    return noms


def _plat(texte: str) -> str:
    """Minuscules, trait d'union et apostrophe = espace : « Météo-France » se retrouve dans « météo france ».
    Faux rejet trouvé chez Nexa le 28/10 : Francis tape le nom sans trait d'union, le modèle l'écrit avec."""
    return " ".join(re.split(r"[\s\-‐‑–'’]+", (texte or "").lower()))


def _racine(mot: str) -> str:
    return mot[:5]


class Consolidateur:
    def __init__(self, racine: Path, tz, appel_llm: AppelLLM, *, modele: str = "",
                 max_tokens_entree: int = 40000, nom_agent: str = "assistant", nom_utilisateur: str = "",
                 interlocuteurs=(), fiches: bool = True, consigne: str = "production", observateur_k: int = 0, cible_k: int = 0,
                 par_echange: bool = False, retrait_retroactif: bool = False, annuaire: Optional[Dict[str, str]] = None,
                 paroles_agent: str = "refuser", garde_disque: float = 90.0):
        self.racine = racine
        # 0.10.2 (24/11/2026) : un fait qui ne repose QUE sur des paroles de l'agent était toujours refusé (règle 4). Chez
        # Nexa, 62 faits en une semaine — une facture préparée, un rendez-vous et ses rappels, des décisions d'installation
        # — n'entraient donc jamais dans sa mémoire. « signer » les garde, signés de l'agent (« Selon Nexa : … ») et soumis
        # au même contrôle de citation que les autres (nombres, noms propres, mots) ; « refuser » = le comportement d'avant.
        self.paroles_agent = paroles_agent if paroles_agent in ("refuser", "signer") else "refuser"
        self.garde_disque = float(garde_disque)          # 0.10.4 : % du disque au-delà duquel on ne consolide plus
        self.fiches = fiches
        self.consigne = consigne                       # « production » ou « adaptee » (docs/17 §11 ; avec un agent seulement)
        self.observateur_k = int(observateur_k or 0)   # docs/17 §18 : 0 = observateur éteint
        self.cible_k = int(cible_k or 0)               # 0.11 (docs/25) : > 0 = le modèle ne voit que la liste ciblée
        self.tz = tz
        self.appel_llm = appel_llm
        self.modele = modele or "inconnu"
        self.max_tokens = max(4000, int(max_tokens_entree))
        self.nom_agent = nom_agent
        self.nom_utilisateur = nom_utilisateur
        # Conversation entre personnes, sans agent (LoCoMo, docs/09) : nom_agent vide, et la liste des
        # interlocuteurs — implicites comme l'utilisateur dans tout ce qu'ils disent.
        self.interlocuteurs = [n for n in (interlocuteurs or ()) if n]
        from . import langues
        self.masque = langues.de_la_memoire(racine)
        self.raw = racine / "raw"
        self.dossier_pages = racine / "pages"
        self.registre = Registre(racine, tz)
        self._consolide = self.raw / ".consolide.jsonl"
        # « 1 échange par lot » (docs/17 §28-§33, décision de Francis du 14/11/2026) : un appel au modèle par échange.
        # Le brut n'est jamais découpé (sa chaîne d'intégrité le fige) : on note les lignes déjà consolidées de chaque
        # lot, et le lot n'entre dans `.consolide.jsonl` que lorsque tous ses échanges le sont.
        self.par_echange = bool(par_echange)
        self._consolide_echanges = self.raw / ".consolide_echanges.jsonl"
        self._retraits_appliques = self.raw / ".retraits_appliques.jsonl"
        self.retrait_retroactif = bool(retrait_retroactif)   # 15/11/2026 : réglage, éteint par défaut
        # 15/11/2026 : les AUTRES interlocuteurs (outils/canal.py) — nom dans le brut → qui c'est, pour la consolidation
        self.annuaire = {str(k): str(v or "") for k, v in (annuaire or {}).items()}
        self._verrou = racine / ".verrou-consolidation"
        self._compactage = None                            # 0.10.3 : rempli quand ce passage a compacté l'historique

    # ── ce qui attend ──────────────────────────────────────────────────────
    def lots_en_attente(self) -> List[str]:
        chaine = self.raw / ".chaine.jsonl"
        if not chaine.exists():
            return []
        faits = set()
        if self._consolide.exists():
            faits = {json.loads(l)["fichier"] for l in self._consolide.read_text(encoding="utf-8").splitlines() if l.strip()}
        lots = [json.loads(l)["fichier"] for l in chaine.read_text(encoding="utf-8").splitlines() if l.strip()]
        return [f for f in lots if f not in faits and (self.raw / f).exists()]

    # ── le passage complet ─────────────────────────────────────────────────
    def consolider(self) -> Dict:
        self.racine.mkdir(parents=True, exist_ok=True)
        # 0.10.4 : garde de disque (proposée par la seconde instance) — au-delà du seuil, pas de passage : rien n'est perdu,
        # le brut attend ; le passage est noté (une ligne) pour que le bulletin le voie.
        u = shutil.disk_usage(self.racine)
        occupe = 100.0 * u.used / u.total if u.total else 0.0
        if occupe >= self.garde_disque:
            r = {"ts": maintenant(self.tz).isoformat(timespec="seconds"), "statut": "disque_plein",
                 "disque_pct": round(occupe, 1), "seuil": self.garde_disque}
            try:
                (self.racine / "telemetrie").mkdir(parents=True, exist_ok=True)
                ajouter_ligne_jsonl(self.racine / "telemetrie" / "consolidations.jsonl", r)
            except OSError:
                pass
            return r
        with open(self._verrou, "a+") as verrou:
            try:
                fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"statut": "deja_en_cours"}
            try:
                return self._consolider()
            finally:
                fcntl.flock(verrou, fcntl.LOCK_UN)

    def _consolider(self) -> Dict:
        t0 = time.monotonic()
        now = maintenant(self.tz)
        retroactif = self._retirer_deja_consolides(now) if self.retrait_retroactif else {}
        lots_attente = self.lots_en_attente()
        notes = self.registre.en_attente()
        echange = None                                 # « 1 échange par lot » : les lignes de l'échange de ce passage
        if self.par_echange and notes:
            # 0.10.8 : les notes en attente passent SEULES, avant les échanges. Collées au premier échange venu, sans
            # rapport avec elles, le petit modèle les ignorait (35 notes sur 61 perdues en novembre chez Nexa).
            lots_attente = []
        elif self.par_echange:
            for f in lots_attente:
                faites = self._lignes_faites(f)
                echange = next((set(e) for e in self._echanges_de(f) if not set(e) <= faites), None)
                if echange:
                    lots_attente = [f]
                    break
                # tous ses échanges sont consolidés (ou il n'a aucune ligne de conversation) : le lot l'est
                ajouter_ligne_jsonl(self._consolide, {"fichier": f, "lot": "echanges" if faites else "vide",
                                                      "ts": now.isoformat(timespec="seconds")})
            else:
                lots_attente = []
        if not lots_attente and not notes:
            return {"statut": "retrait", **retroactif} if retroactif else {"statut": "rien"}

        # 1. Sources, dans la limite du budget
        sources: Dict[str, Tuple[str, bool]] = {}      # réf → (texte, dit_par_agent)
        ancres: Dict[str, str] = {}                    # réf → moment où la ligne a été dite (R2)
        locuteurs: Dict[str, str] = {}                 # réf → qui parle (l'en-tête du message), 15/11/2026
        blocs, lots, budget = [], [], self.max_tokens
        for f in lots_attente:
            lignes = self._lignes_de(f)
            if echange is not None:
                lignes = [(n, t) for n, t in lignes if n in echange]
            cout = sum(estimer_tokens(t) for _, t in lignes) + 50
            if lots and cout > budget:
                break                                  # le reste au prochain passage
            lots.append(f)
            budget -= cout
            jour_lot, ouverture = self._date_du_lot(f)
            if jour_lot:
                blocs.append(f"── raw/{f} : {self.masque.entete_lot(jour_lot, getattr(self.tz, 'key', ''))}")
            entete_message = ""                        # un message sur plusieurs lignes : l'heure est
            for n, t in lignes:                        # sur la première, les suivantes en héritent
                ref = f"raw/{f}:{n}"
                if re.match(r"\[\d\d:\d\d ", t):
                    entete_message = t
                # Qui parle : l'EN-TÊTE du message, pas la ligne — la 2e ligne d'un message de l'agent est encore
                # l'agent (défaut trouvé le 16/10 ; 0 fait concerné, le filet avait un trou). « systeme » = un avis.
                # Sans agent (conversation entre personnes, docs/10) : personne n'est « l'agent ».
                parleurs = "|".join(re.escape(x) for x in (self.nom_agent, QUI_AVIS) if x)
                sources[ref] = (t, bool(re.match(rf"\[\d\d:\d\d (?:{parleurs})\]", entete_message or t)))
                qui = re.match(r"\[\d\d:\d\d ([^\]\s]+)\]", entete_message or t)
                if qui:
                    locuteurs[ref] = qui.group(1)
                if jour_lot:
                    ancres[ref] = _temps.dit_le(jour_lot, ouverture, entete_message or t)
                blocs.append(f"[{ref}] {t}")
        for e in notes:
            ref = f"registre:{e['id']}"
            sources[ref] = (e["texte"], False)
            if re.match(r"\d{4}-\d{2}-\d{2}", str(e.get("date") or "")):
                ancres[ref] = str(e["date"])[:16]
            blocs.append(f"[{ref}] ({e['privacy']}) {e['texte']}")

        # Un lot sans aucune ligne de conversation (seulement des repères : consigne « ne note
        # pas ça », compression, ou tout retiré) ne justifie pas un appel au modèle. Défaut trouvé
        # à la revue du 23/09/2026 : la fermeture forcée de 23h55 pouvait produire un tel lot.
        if not any(b.startswith("[") for b in blocs):
            for f in lots:
                ajouter_ligne_jsonl(self._consolide, {"fichier": f, "lot": "vide",
                                                      "ts": now.isoformat(timespec="seconds")})
            self._journaliser_passage(now, lots, notes, [], [], [], 0, 0, t0, statut="vide")
            return {"statut": "vide", "lots": lots}

        existantes = _pages.lister(self.dossier_pages)
        obs = None
        if self.observateur_k or self.cible_k:          # docs/17 §18 : la liste ciblée, observée ou (0.11) montrée
            try:
                from . import observateur as _obs
                obs = _obs.selection(self.racine, blocs, [p.entete.get("node") for p in existantes],
                                     implicites=(self.nom_utilisateur, self.nom_agent), k=self.cible_k or self.observateur_k)
            except Exception as e:
                obs = {"erreur": f"{type(e).__name__}: {e}"[:200]}
        visibles = [p for p in existantes if p.entete.get("node") not in NOEUDS_RESERVES]   # 0.10.6
        montrees = visibles
        if self.cible_k and obs and obs.get("selection") is not None:
            # 0.11 (docs/25) : le modèle ne voit que les sujets trouvés pour CES messages (texte + FCM), plus les pages de
            # règles (elles se trouvent par situation, pas par les mots : 4 des 8 ratés de l'observateur) et les pages de
            # l'utilisateur et de l'agent. Le rattachement des noms reste fait sur TOUTES les pages (`alias_vers_noeud`) :
            # un sujet que le modèle nomme sans l'avoir vu rejoint quand même sa page. Une panne : la liste entière.
            sel = set(obs["selection"]) | {_pages.slug(self.nom_utilisateur or ""), _pages.slug(self.nom_agent or "")}
            montrees = [p for p in visibles if p.entete.get("node") in sel or p.entete.get("node_type") == "etat_agent"]
            obs["montrees"] = len(montrees)
        catalogue = "\n".join(
            f"- {p.entete.get('node')} ({p.entete.get('node_type')}) : "
            + ", ".join(a for l in (p.entete.get("aliases") or {}).values() for a in (l or []))
            for p in montrees) or self.masque.textes["aucun"]
        locuteur = self.nom_utilisateur or (self.interlocuteurs[0].lower() if self.interlocuteurs else "")
        if self.consigne == "petit_modele" and self.nom_agent:             # docs/20 : Luna, Haiku 5.5
            systeme = self.masque.consigne_consolidation_petit_modele(locuteur)
        elif self.consigne == "adaptee" and self.nom_agent:
            systeme = self.masque.consigne_consolidation_adaptee(locuteur)
        else:
            systeme = self.masque.consigne_consolidation(avec_agent=bool(self.nom_agent), exemple_locuteur=locuteur)
        if self.nom_utilisateur:
            systeme += self.masque.consigne_personnes(self.nom_utilisateur, _pages.slug(self.nom_utilisateur))
        elif self.interlocuteurs:
            systeme += self.masque.consigne_interlocuteurs(self.interlocuteurs)
        # 15/11/2026 : un AUTRE interlocuteur que l'utilisateur et l'agent parle dans ces lignes (canal d'échange,
        # outils/canal.py). La consigne qualifiée ne connaît que l'utilisateur : sans ce paragraphe, ses paroles risquent
        # d'être prêtées à l'utilisateur. Ajouté SEULEMENT dans ce cas : les passages ordinaires restent identiques.
        autres = sorted({m.group(1) for t, _ in sources.values() for m in [re.match(r"\[\d\d:\d\d ([^\]\s]+)\]", t)] if m}
                        - {self.nom_utilisateur, self.nom_agent, QUI_AVIS, ""})
        if self.nom_utilisateur and autres:
            systeme += self.masque.consigne_autres_interlocuteurs([(n, self.annuaire.get(n, "")) for n in autres],
                                                                  self.nom_utilisateur, self.nom_agent)
        # B+ (docs/08 §8) : les concepts existants, avec le début de leur champ lexical, pour être réutilisés
        from . import graphe as _graphe
        thesaurus = _graphe.charger_thesaurus(self.racine)
        T = self.masque.textes
        concepts_txt = "\n".join(f"- {c} : {', '.join((v.get(self.masque.code) or [])[:4])}"
                                 for c, v in sorted((thesaurus.get("concepts") or {}).items())) or T["aucun"]
        messages = [{"role": "system", "content": systeme},
                    {"role": "user", "content": f"{T['noeuds_existants']}\n{catalogue}\n\n{T['concepts_existants']}\n{concepts_txt}"
                                                f"\n\n{T['sources']}\n" + "\n".join(blocs)}]
        tokens_entree = sum(estimer_tokens(m["content"]) for m in messages)

        # 2. L'appel
        reponse = self.appel_llm(messages)
        fragments = self._extraire(reponse)
        nouveaux_concepts = self._concepts_nouveaux(reponse, self.masque)
        concepts_connus = set((thesaurus.get("concepts") or {})) | set(nouveaux_concepts)
        concepts_utilises = set()
        if fragments is None:
            self._journaliser_passage(now, lots, notes, [], [("reponse", "JSON illisible")], [], tokens_entree,
                                      estimer_tokens(reponse or ""), t0, statut="echec_json")
            return {"statut": "echec_json", "extrait": (reponse or "")[:300]}

        # 3. Contrôle, puis écriture
        alias_vers_noeud = _pages.index_alias(visibles)  # 0.10.6 : une page réservée n'attire plus rien par ses alias
        par_noeud: Dict[str, _pages.Page] = {p.entete.get("node"): p for p in existantes}
        acceptes, rejetes, creees, cites, dates_retirees = [], [], [], {}, []
        touchees = set()                               # seules ces pages sont réécrites (test de charge, 24/11)
        renommes = 0                                   # 0.10.6 : noms réservés remplacés par un alias
        refus_notes: Dict[str, str] = {}               # 0.10.8 : note du registre → raison du refus de son fait
        agents_signes = 0                                  # 0.10.2 : faits de l'agent gardés, signés
        date = now.date().isoformat()
        lot_id = f"{date}_{now.strftime('%H%M%S')}"
        for frag in fragments:
            ok, raison = self._controler(frag, sources)
            if not ok:
                rejetes.append((frag.get("fait", "")[:120], raison))
                for s in frag.get("src") or ():
                    if str(s).startswith("registre:"):
                        refus_notes[str(s).split(":", 1)[1]] = raison
                continue
            nom = self._nom_de_noeud(frag)
            if nom != _pages.slug(frag["noeud"]):
                renommes += 1                          # 0.10.6 : « nouveau » → le premier alias
            cible = alias_vers_noeud.get(nom)
            noeud = cible if cible and cible not in NOEUDS_RESERVES else nom
            page = par_noeud.get(noeud)
            if page is None and self._utilisateur_deforme(noeud, frag, sources) and _pages.slug(self.nom_utilisateur) in par_noeud:
                noeud, frag = _pages.slug(self.nom_utilisateur), {**frag, "alias": {}}     # 03/12 : « francises » → « francis »
                page = par_noeud[noeud]
                renommes += 1
            if page is None:
                page = _pages.Page.nouvelle(self.dossier_pages, noeud, frag.get("type_noeud", "concept"),
                                            frag.get("alias") or {}, date, self.modele)
                par_noeud[noeud] = page
                creees.append(noeud)
                for a in [noeud] + [x for l in (frag.get("alias") or {}).values() for x in (l or [])]:
                    alias_vers_noeud[_pages.slug(a)] = noeud
            else:
                avant = repr(page.entete.get("aliases"))
                page.fusionner_alias(frag.get("alias") or {})
                if repr(page.entete.get("aliases")) != avant:
                    touchees.add(noeud)
            # R2 — le temps : dit_le par le code, event_time/echeance vérifiés, date en clair ajoutée
            cles = [c for r in frag["src"] for c in self._deplier(str(r)) if c in sources]
            moments = sorted(ancres[c] for c in cles if c in ancres)
            moment = moments[0] if moments else None
            jour = _temps._lire(moment)[0] if moment else None
            cite = " ".join(_temps.sans_horodatage(sources[c][0]) for c in cles)
            quand, retrait_q = _temps.verifier(frag.get("event_time"), cite, jour, self.masque)
            echeance, retrait_e = _temps.verifier(frag.get("echeance"), cite, jour, self.masque)
            for r in (retrait_q, retrait_e):
                if r:
                    dates_retirees.append((frag["fait"][:120], r))
            fait = frag["fait"].rstrip(" .")
            # 15/11/2026 : un fait qui ne cite qu'un AUTRE interlocuteur porte sa source dans son texte, par le code — le
            # modèle l'omet parfois (« Francis a décidé… » dit par main_claude) et Nexa relirait l'information sans sa source
            tiers = self._tiers(cles, locuteurs)
            if tiers and _plat(tiers) not in _plat(fait):
                fait = self.masque.textes["selon"].format(qui=tiers) + fait
            if frag.get("_agent"):                         # 0.10.2 : les paroles de l'agent, signées de son nom par le code
                tiers = self.nom_agent
                if _plat(self.nom_agent) not in _plat(fait):
                    fait = self.masque.textes["selon"].format(qui=self.nom_agent[:1].upper() + self.nom_agent[1:]) + fait
                agents_signes += 1
            fait = (fait + _temps.suffixe(fait, quand, m=self.masque)
                    + (_temps.suffixe(fait, echeance, self.masque.prefixe_echeance, self.masque) if echeance and echeance != quand else "")
                    + ".")
            meta = {"conf": frag.get("conf"), "src": ",".join(frag["src"]), "dit_le": moment,
                    "event_time": quand, "echeance": echeance,
                    "speaker": tiers or frag.get("speaker"),
                    "privacy": frag.get("privacy") if frag.get("privacy") in ("personnel", "confidentiel") else None,
                    "protected": "true" if frag.get("protected") else None, "lot": lot_id}
            # B+ : 1 à 3 concepts, connus ou définis dans ce passage ; un concept sans définition est ignoré
            cs = [c for c in dict.fromkeys(_pages.slug(str(x)) for x in (frag.get("concepts") or [])) if c in concepts_connus][:3]
            if cs:
                meta["concepts"] = ",".join(cs)
                concepts_utilises.update(cs)
            if page.ajouter(frag["section"], fait, meta):
                page.entete["updated"] = date
                prov = page.entete.setdefault("consolidated_from", [])
                for s in frag["src"]:
                    base = s.split(":")[0] + (":" + s.split(":")[1] if s.startswith("registre") else "")
                    if base not in prov:
                        prov.append(base)
                acceptes.append((noeud, frag["section"], fait))
                touchees.add(noeud)
                for s in frag["src"]:
                    if s.startswith("registre:"):
                        cites[s.split(":", 1)[1]] = page.chemin.name
        for n in touchees.union(creees):               # une page que ce passage n'a pas changée n'est pas réécrite
            p = par_noeud[n]
            if p.chemin.exists() or any(p.sections.values()):
                p.ecrire()
        # Fiches d'identité (docs/12) : les pages touchées par ce passage, réécrites depuis la page ENTIÈRE.
        # Un second appel, court ; une panne laisse les anciennes fiches (partiel > rien).
        rapport_fiches = None
        if self.fiches and acceptes:
            touchees = [par_noeud[n] for n in dict.fromkeys(a[0] for a in acceptes) if n in par_noeud]
            try:
                rf = _fiches.rediger(touchees, self.appel_llm, date, connus=(self.nom_utilisateur, self.nom_agent))
                rapport_fiches = {k: rf[k] for k in ("statut", "demandees", "ecrites", "inchangees", "absentes",
                                                     "appels", "tokens_entree", "tokens_sortie")}
                rapport_fiches["refusees"] = [{"noeud": x[0], "raison": x[1]} for x in rf["refusees"]]
            except Exception as e:
                rapport_fiches = {"statut": "echec", "erreur": f"{type(e).__name__}: {e}"[:200]}

        # 4. Registres d'avancement, index, journal, intégrité
        for f in lots:
            if echange is not None:
                ajouter_ligne_jsonl(self._consolide_echanges, {"fichier": f, "lignes": [min(echange), max(echange)],
                                                               "lot": lot_id, "ts": now.isoformat(timespec="seconds")})
                faites = self._lignes_faites(f)
                if all(set(e) <= faites for e in self._echanges_de(f)):
                    ajouter_ligne_jsonl(self._consolide, {"fichier": f, "lot": lot_id, "ts": now.isoformat(timespec="seconds")})
            else:
                ajouter_ligne_jsonl(self._consolide, {"fichier": f, "lot": lot_id, "ts": now.isoformat(timespec="seconds")})
        notes_gardees = []
        for e in notes:
            if cites.get(e["id"]):
                self.registre.marquer_integre(e["id"], cites[e["id"]], lot_id)
                continue
            # 0.10.8 : aucune page n'a reçu de fait de cette note → elle reste en attente ; au bout de TENTATIVES_MAX
            # passages, « non_retenue », raison gardée, signalée au bulletin (jamais plus de perte silencieuse).
            raison = self.masque.textes["note_refusee"].format(raison=refus_notes[e["id"]]) if e["id"] in refus_notes \
                else self.masque.textes["note_ignoree"]
            if self.registre.noter_tentative(e["id"], lot_id, raison) >= _registre.TENTATIVES_MAX:
                self.registre.marquer_integre(e["id"], "", lot_id, etat="non_retenue", raison=raison)
            else:
                notes_gardees.append(e["id"])
        sur_disque = sorted((p for p in par_noeud.values() if p.chemin.exists()), key=lambda p: p.chemin.name)
        self._ecrire_index(sur_disque)                 # les pages déjà en mémoire : pas de relecture du disque
        self._ecrire_log(date, lot_id, lots, notes, acceptes, rejetes, creees)
        # B+ : le thésaurus s'enrichit des concepts nouveaux EFFECTIVEMENT utilisés (un seul écrivain)
        ajouts = {c: v for c, v in nouveaux_concepts.items() if c in concepts_utilises and c not in (thesaurus.get("concepts") or {})}
        if ajouts:
            thesaurus.setdefault("concepts", {}).update(ajouts)
            _graphe.enregistrer_thesaurus(self.racine, thesaurus)
        # Étape 5 : le graphe est recalculé depuis les pages (fonction des pages, zéro appel au modèle).
        # Un échec n'annule pas la consolidation : les pages sont écrites, il sera recalculé au
        # passage suivant (panne = dégradation).
        try:
            from . import graphe as _graphe
            g = _graphe.calculer(self.racine, implicites=(self.nom_utilisateur, self.nom_agent, *self.interlocuteurs),
                                 pages=sur_disque)
            graphe_resume = {k: g.get(k) for k in ("statut", "noeuds", "aretes", "duree_ms", "alerte")}
        except Exception as e:
            graphe_resume = {"statut": "echec", "erreur": f"{type(e).__name__}: {e}"[:200]}
        self._chainer_pages(lot_id, now)
        git = self._git_commit(f"consolidation {lot_id} — {len(acceptes)} faits, {len(creees)} nouveaux nœuds")
        if obs is not None:                            # docs/17 §18 : ce que le modèle a fait, comparé à la sélection
            try:
                from . import observateur as _obs
                ligne = obs if "erreur" in obs else _obs.bilan(obs, [p.entete.get("node") for p in existantes], acceptes,
                                                                creees, implicites=(self.nom_utilisateur, self.nom_agent))
                (self.racine / "telemetrie").mkdir(parents=True, exist_ok=True)
                ajouter_ligne_jsonl(self.racine / "telemetrie" / "catalogue_observateur.jsonl",
                                    {"ts": now.isoformat(timespec="seconds"), "lot": lot_id, **ligne})
            except Exception:
                pass
        rapport = self._journaliser_passage(now, lots, notes, acceptes, rejetes, creees, tokens_entree,
                                            estimer_tokens(reponse or ""), t0, statut="ok", git=git,
                                            dates_retirees=dates_retirees, graphe=graphe_resume, fiches=rapport_fiches,
                                            agents=agents_signes, renommes=renommes)
        return rapport

    @staticmethod
    def _nom_de_noeud(frag: Dict) -> str:
        """Le nœud d'un fragment, en slug. 0.10.6 : un nom réservé (« nouveau »…) est remplacé par le premier alias qui
        ne l'est pas — le sujet que le modèle voulait nommer ; "" s'il n'y en a aucun."""
        n = _pages.slug(str(frag.get("noeud") or ""))
        if n and n not in NOEUDS_RESERVES:
            return n
        for liste in (frag.get("alias") or {}).values():
            for a in (liste or []):
                s = _pages.slug(str(a))
                if s and s not in NOEUDS_RESERVES:
                    return s
        return ""

    def _utilisateur_deforme(self, noeud: str, frag: Dict, sources: Dict[str, Tuple[str, bool]]) -> bool:
        """Un sujet NOUVEAU qui n'est que le nom de l'utilisateur mal écrit (« francises », « franc », « francie », vus avec
        Luna le 03/12/2026) : un seul mot, à deux lettres près (une seule si le nom a cinq lettres ou moins), qu'aucune ligne
        citée ne contient. « Francisco » ou « franc », prononcés, restent des sujets."""
        from .rappel import _distance
        u = _pages.slug(self.nom_utilisateur or "")
        borne = 1 if len(u) <= 5 else 2
        if not u or noeud == u or not re.fullmatch(r"[a-z]{4,}", noeud) or _distance(noeud, u, borne) > borne:
            return False
        cite = " ".join(sources[c][0] for r in frag.get("src") or () for c in self._deplier(str(r)) if c in sources)
        return noeud not in {_pages.slug(m) for m in re.findall(r"\w+", cite)}      # mot à mot : slug() coupe à 60 caractères

    # ── contrôle de citation ───────────────────────────────────────────────
    def _controler(self, frag: Dict, sources: Dict[str, Tuple[str, bool]]) -> Tuple[bool, str]:
        fait = str(frag.get("fait") or "").strip()
        if not fait:
            return False, "fait vide"
        if frag.get("section") not in SECTIONS_VALIDES:
            return False, f"section inconnue : {frag.get('section')}"
        if not _pages.slug(str(frag.get("noeud") or "")):
            return False, "nœud absent"
        if not self._nom_de_noeud(frag):
            return False, "nom de nœud réservé, sans alias pour le remplacer"
        refs = frag.get("src") or []
        if isinstance(refs, str):
            refs = [refs]
        textes, que_agent = [], True
        for r in refs:
            for cle in self._deplier(str(r)):
                if cle in sources:
                    textes.append(_temps.sans_horodatage(sources[cle][0]))
                    que_agent = que_agent and sources[cle][1]
        if not textes:
            return False, "aucune source valide citée"
        cite = " ".join(textes)
        if que_agent:
            if self.paroles_agent != "signer" or not self.nom_agent:
                return False, "repose seulement sur des paroles de l'agent"
            frag["_agent"] = True                         # gardé s'il passe le reste du contrôle ; signé à l'écriture
        m = self.masque
        nombres_cites = set(_nombres(cite, m)) | _temps.nombres_en_lettres(cite, m)
        for n in _nombres(fait, m):
            if n not in nombres_cites:
                return False, f"nombre absent des sources : {n}"
        cite_bas = _plat(cite)
        # Le nom de l'utilisateur et celui de l'agent sont implicites dans tout ce qu'ils disent :
        # « demande à Francis de regrouper les visites » ne cite pas « Francis », et c'est normal.
        # Défaut trouvé sur GPT-6 le 22/09 : la contrainte personnelle était rejetée, donc perdue.
        connus = {n.lower() for n in (self.nom_utilisateur, self.nom_agent, *self.interlocuteurs) if n}
        for nom in _noms_propres(fait):
            if nom.lower() in connus:
                continue
            if _plat(nom) not in cite_bas:
                return False, f"nom propre absent des sources : {nom}"
        # L'utilisateur, l'agent, et les mots qui les désignent sont implicites dans tout ce qui se dit :
        # ils ne comptent ni pour ni contre (D5). Régression trouvée le 27/09 : depuis que R2 retire
        # l'horodatage « [12:20 francis] » des sources, « Francis autorise… » comptait CONTRE le fait.
        implicites = {x.lower() for x in connus} | m.roles
        mots_fait = {x for x in _mots_pleins(fait, m) if x not in implicites}
        racines_cite = {_racine(x) for x in _mots_pleins(cite, m)}
        communs = [x for x in mots_fait if _racine(x) in racines_cite]
        minimum = 1 if len(mots_fait) <= 3 else 2
        if len(communs) < minimum or (mots_fait and len(communs) / len(mots_fait) < 0.4):
            return False, f"trop peu de mots en commun avec les sources ({len(communs)}/{len(mots_fait)})"
        frag["src"] = [str(r) for r in refs]
        return True, ""

    @staticmethod
    def _deplier(ref: str) -> List[str]:
        """`raw/x.md:12-14` → [raw/x.md:12, :13, :14] ; `registre:ab12cd34` → tel quel."""
        ref = ref.strip().strip("[]")
        m = re.match(r"^(raw/[^:]+):(\d+)(?:-(\d+))?$", ref)
        if m:
            a, b = int(m.group(2)), int(m.group(3) or m.group(2))
            if b < a or b - a > 50:
                return []
            return [f"{m.group(1)}:{n}" for n in range(a, b + 1)]
        return [ref] if ref.startswith("registre:") else []

    # ── lecture du brut ────────────────────────────────────────────────────
    def _retraits(self) -> Dict[str, set]:
        """Lignes retirées par l'utilisateur, par fichier — `raw/.retraits.jsonl` fait autorité."""
        sortie: Dict[str, set] = {}
        chemin = self.raw / ".retraits.jsonl"
        if chemin.exists():
            for ligne in chemin.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(ligne)
                    a, b = r["lignes"]
                    sortie.setdefault(r["fichier"], set()).update(range(int(a), int(b) + 1))
                except Exception:
                    continue
        return sortie

    def _date_du_lot(self, fichier: str) -> Tuple[Optional["date"], Optional[str]]:
        """(jour d'ouverture du lot, « HH:MM » d'ouverture) depuis son en-tête ; à défaut, son nom."""
        from datetime import date as _date
        tete = (self.raw / fichier).read_text(encoding="utf-8")[:600]
        m = re.search(r"^date:\s*(\d{4})-(\d{2})-(\d{2})", tete, re.M) or re.match(r"(\d{4})-(\d{2})-(\d{2})", fichier)
        o = re.search(r"^ouvert_le:\s*\S+T(\d\d:\d\d)", tete, re.M)
        try:
            return (_date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None,
                    o.group(1) if o else None)
        except ValueError:
            return None, None

    def _tiers(self, cles, locuteurs: Dict[str, str]) -> Optional[str]:
        """L'AUTRE interlocuteur qui a dit le fait (15/11/2026, canal d'échange) : quand les lignes citées, hors agent et
        avis, sont toutes d'un même interlocuteur qui n'est pas l'utilisateur. Le fait est alors signé de son nom par le
        code, quoi qu'ait écrit le modèle : ses paroles ne sont jamais prêtées à l'utilisateur. Sinon None (l'utilisateur
        cité, registre) : le choix du modèle reste."""
        tiers = {locuteurs.get(c) for c in cles} - {self.nom_agent, QUI_AVIS, None, ""}
        if len(tiers) == 1 and self.nom_utilisateur and self.nom_utilisateur not in tiers:
            return next(iter(tiers))
        return None

    def _retirer_deja_consolides(self, now) -> Dict:
        """Retrait rétroactif (14/11/2026, défaut signalé par la seconde instance) : « oublie ce que je viens de dire » ne
        faisait qu'empêcher la consolidation FUTURE des lignes visées ; si leur lot était déjà consolidé (fermé au seuil,
        ou juste avant le retrait), les faits restaient. Ici, sous le verrou de la consolidation (un seul écrivain), chaque
        retrait nouveau retire les faits qui citent une de ses lignes — au registre `oublis/` (raison « retrait »,
        `oubli.restaurer` les remet), le brut et git gardant la trace. Rend {} quand il n'y a rien à faire."""
        chemin = self.raw / ".retraits.jsonl"
        if not chemin.exists():
            return {}
        canon = lambda l: json.dumps(json.loads(l), ensure_ascii=False, sort_keys=True)
        faits = set()
        if self._retraits_appliques.exists():
            faits = {canon(l) for l in self._retraits_appliques.read_text(encoding="utf-8").splitlines() if l.strip()}
        nouveaux = [l for l in chemin.read_text(encoding="utf-8").splitlines() if l.strip() and canon(l) not in faits]
        if not nouveaux:
            return {}
        vises: Dict[str, set] = {}
        for l in nouveaux:
            x = json.loads(l)
            vises.setdefault(x["fichier"], set()).update(range(int(x["lignes"][0]), int(x["lignes"][1]) + 1))
        from . import oubli as _oubli
        cibles = []
        for p in _pages.lister(self.dossier_pages):
            for f in _oubli.faits_de(p):
                for ref in str(f["meta"].get("src") or "").split(","):
                    r = re.match(r"raw/([^:]+):(\d+)(?:-(\d+))?$", ref.strip())
                    if r and vises.get(r.group(1), set()) & set(range(int(r.group(2)), int(r.group(3) or r.group(2)) + 1)):
                        cibles.append({"page": p.chemin.name, "fait": f["fait"]}); break
        resultat = {}
        if cibles:
            resultat = _oubli.appliquer(self.racine, {"oublies": cibles}, now, raison="retrait")
            self._chainer_pages(f"retrait_{now.strftime('%Y-%m-%d_%H%M%S')}", now)   # 0.10.4 : avant, hors chaîne
            self._ecrire_index()
            try:
                from . import graphe as _graphe
                _graphe.calculer(self.racine, implicites=(self.nom_utilisateur, self.nom_agent, *self.interlocuteurs))
            except Exception:
                pass                                   # recalculé au passage suivant
            date, T = now.date().isoformat(), self.masque.textes
            with open(self.racine / "log.md", "a", encoding="utf-8") as j:
                j.write(T["log_retrait"].format(date=date, heure=now.strftime("%H:%M:%S"), faits=resultat["faits_retires"]))
            self._git_commit(T["git_retrait"].format(date=date, faits=resultat["faits_retires"]))
        with open(self._retraits_appliques, "a", encoding="utf-8") as j:
            for l in nouveaux:
                j.write(canon(l) + "\n")
        return {"retraits": len(nouveaux), "faits_retires": resultat.get("faits_retires", 0)}

    def _echanges_de(self, fichier: str) -> List[List[int]]:
        """Les échanges d'un lot (numéros de ligne RÉELS) : un message de quelqu'un d'autre que l'agent ouvre un échange,
        les messages de l'agent qui suivent en font partie ; des lignes en tête de lot, avant tout message d'un autre,
        forment un échange à part. Le découpage du banc (banc/modeles/decouper.py, mode « echange »), lignes retirées
        et repères exclus de la même façon (`_lignes_de`)."""
        echanges = []
        for n, t in self._lignes_de(fichier):
            m = re.match(r"\[\d\d:\d\d ([a-z_]+)\]", t)
            if not echanges or (m and m.group(1) != self.nom_agent):
                echanges.append([])
            echanges[-1].append(n)
        return echanges

    def _lignes_faites(self, fichier: str) -> set:
        """Les lignes d'un lot déjà consolidées, échange par échange (`.consolide_echanges.jsonl`)."""
        faites = set()
        if self._consolide_echanges.exists():
            for l in self._consolide_echanges.read_text(encoding="utf-8").splitlines():
                if l.strip():
                    x = json.loads(l)
                    if x.get("fichier") == fichier:
                        faites.update(range(int(x["lignes"][0]), int(x["lignes"][1]) + 1))
        return faites

    def _lignes_de(self, fichier: str) -> List[Tuple[int, str]]:
        """Lignes de conversation d'un lot, avec leur numéro RÉEL dans le fichier (1-based).

        Les lignes retirées par l'utilisateur (« oublie ce que je viens de dire », « ne note pas
        ça » rétrospectif) restent dans le fichier mais ne sont jamais montrées au modèle.
        """
        retirees = self._retraits().get(fichier, set())
        sortie, dans_echanges = [], False
        for n, ligne in enumerate((self.raw / fichier).read_text(encoding="utf-8").splitlines(), start=1):
            if ligne.startswith("## Échanges"):
                dans_echanges = True
                continue
            if dans_echanges and ligne.strip() and not ligne.lstrip().startswith("<!--") and n not in retirees:
                sortie.append((n, ligne))
        return sortie

    @staticmethod
    def _extraire(reponse: str) -> Optional[List[Dict]]:
        if not reponse:
            return None
        debut, fin = reponse.find("{"), reponse.rfind("}")
        if debut < 0 or fin <= debut:
            return None
        try:
            donnees = json.loads(reponse[debut:fin + 1])
        except json.JSONDecodeError:
            return Consolidateur._sauver(reponse)
        frags = donnees.get("fragments") if isinstance(donnees, dict) else None
        return [f for f in frags if isinstance(f, dict)] if isinstance(frags, list) else None

    @staticmethod
    def _sauver(reponse: str) -> Optional[List[Dict]]:
        """JSON illisible (sortie coupée par la limite de longueur, ou virgule / guillemet de travers) : on garde les
        fragments COMPLETS écrits avant l'erreur, au lieu de jeter la session entière. Trouvé par LongMemEval le
        27/10/2026 (docs/13 §14.4) : 2 à 6 sessions sur ≈ 380 perdues ainsi, davantage quand la consigne demande plus de
        faits. Les fragments sauvés passent le même contrôle de citation que les autres."""
        m = re.search(r'"fragments"\s*:\s*\[', reponse)
        if not m:
            return None
        dec, pos, sortie = json.JSONDecoder(), m.end(), []
        while True:
            while pos < len(reponse) and reponse[pos] in " \t\r\n,":
                pos += 1
            if pos >= len(reponse) or reponse[pos] != "{":
                break
            try:
                obj, pos = dec.raw_decode(reponse, pos)
            except json.JSONDecodeError:
                break
            if isinstance(obj, dict):
                sortie.append(obj)
        return sortie or None

    @staticmethod
    def _concepts_nouveaux(reponse: str, m=None) -> Dict[str, Dict]:
        """B+ : les concepts nouveaux proposés, avec leur champ lexical (langue de la mémoire ≤ 12, l'autre ≤ 6)."""
        m = _m(m)
        debut, fin = (reponse or "").find("{"), (reponse or "").rfind("}")
        try:
            donnees = json.loads(reponse[debut:fin + 1]) if debut >= 0 and fin > debut else {}
        except json.JSONDecodeError:
            return {}
        sortie = {}
        for c, v in ((donnees.get("concepts_nouveaux") if isinstance(donnees, dict) else None) or {}).items():
            s = _pages.slug(str(c))
            if s and isinstance(v, dict):
                sortie[s] = {m.code: [str(x) for x in (v.get(m.code) or [])][:12], m.autre: [str(x) for x in (v.get(m.autre) or [])][:6]}
        return sortie

    # ── index, journal, intégrité ──────────────────────────────────────────
    def _ecrire_index(self, pages=None) -> None:
        lignes = [self.masque.textes["index"]]
        for p in (pages if pages is not None else _pages.lister(self.dossier_pages)):
            n = p.nb_fragments()
            fiche = str(p.entete.get("summary") or "").replace("|", "/")
            alias = ((fiche[:INDEX_FICHE].rsplit(" ", 1)[0] + " …" if len(fiche) > INDEX_FICHE else fiche)
                     or ", ".join(a for l in (p.entete.get("aliases") or {}).values() for a in (l or []))[:80])
            lignes.append(f"| [{p.entete.get('node')}](pages/{p.chemin.name}) | {p.entete.get('node_type')} | {alias} "
                          f"| {n['semantic']}/{n['episodic']}/{n['procedural']}/{n['prospective']} | {p.entete.get('updated')} |")
        (self.racine / "INDEX.md").write_text("\n".join(lignes) + "\n", encoding="utf-8")

    def _ecrire_log(self, date, lot_id, lots, notes, acceptes, rejetes, creees) -> None:
        chemin = self.racine / "log.md"
        T = self.masque.textes
        entete = "" if chemin.exists() else T["log_entete"]
        detail = [T["log_passage"].format(date=date, lot=lot_id),
                  T["log_sources"].format(lots=len(lots), notes=len(notes)),
                  T["log_faits"].format(faits=len(acceptes), noeuds=len(creees))
                  + (f" : {', '.join(creees)}" if creees else ""),
                  T["log_rejets"].format(rejets=len(rejetes))]
        detail += [f"  - « {f} » → {r}" for f, r in rejetes]
        with open(chemin, "a", encoding="utf-8") as fh:
            fh.write(entete + "\n".join(detail) + "\n")

    def _chainer_pages(self, lot_id: str, now) -> None:
        """La chaîne des pages (`chaine.py`, 0.10.5 = format de la seconde instance) : les pages changées ou retirées."""
        _chaine.chainer(self.dossier_pages, lot_id, now)

    def _git_commit(self, message: str) -> str:
        def git(*args):
            return subprocess.run(["git", "-C", str(self.racine), *args], capture_output=True, text=True, timeout=30)
        try:
            if not (self.racine / ".git").exists():
                git("init", "-q")
            # 0.10.4 : le graphe (recalculé depuis les pages à chaque passage) et la télémétrie (un journal technique)
            # restent sur le disque mais sortent de l'historique : git les recopiait en entier à chaque commit (198 Mo
            # bruts cumulés pour aretes.json chez Nexa). Une mémoire existante est migrée au premier commit.
            ignore = self.racine / ".gitignore"
            actuel = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
            manque = [x for x in GIT_IGNORE if x not in actuel]
            if manque:
                ignore.write_text("\n".join(actuel + manque) + "\n", encoding="utf-8")
                git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "graphe", "telemetrie")
            # Un arrêt brutal pendant un commit (redémarrage de la passerelle) laisse
            # .git/index.lock : tous les commits suivants échoueraient en silence. On ne le retire
            # que s'il a plus de dix minutes — aucun commit légitime ne dure aussi longtemps.
            verrou_git = self.racine / ".git" / "index.lock"
            if verrou_git.exists() and time.time() - verrou_git.stat().st_mtime > 600:
                verrou_git.unlink()
            git("add", "-A")
            r = git("-c", "user.name=EXIA SEED", "-c", "user.email=exia-seed@localhost", "commit", "-q", "-m", message)
            if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
                return "erreur: " + (r.stderr or r.stdout).strip()[:120]
            tete = git("rev-parse", "--short", "HEAD").stdout.strip() or "ok"
            self._compacter()
            return tete
        except Exception as e:
            return f"git indisponible: {e}"[:120]

    def _compacter(self) -> None:
        """0.10.3 (25/11/2026) : l'historique se compacte une fois par semaine. Chaque commit recopie en entier le journal,
        la chaîne d'intégrité et la télémétrie ; sans compactage, chez Nexa, 369 commits avaient laissé 6 851 objets en
        vrac (110 Mo) que « git gc » ramène à 4 Mo sans rien changer au contenu (test de charge de la seconde instance : 425 Mo
        à 500 échanges). Appelé sous le verrou de la consolidation (un seul écrivain). Une panne ne bloque rien : le
        repère n'avance pas, on retente au passage suivant (partiel > rien)."""
        repere = self.racine / ".git" / "exia-seed-compactage"
        if repere.exists() and time.time() - repere.stat().st_mtime < COMPACTAGE_JOURS * 86400:
            return
        t0 = time.monotonic()
        try:
            r = subprocess.run(["git", "-C", str(self.racine), "gc", "--quiet"], capture_output=True, text=True, timeout=600)
            ok = r.returncode == 0
        except Exception:
            ok = False
        if ok:
            repere.touch()
        self._compactage = {"statut": "ok" if ok else "echec", "duree_s": round(time.monotonic() - t0, 1)}

    def _journaliser_passage(self, now, lots, notes, acceptes, rejetes, creees, tok_in, tok_out, t0,
                             statut: str, git: str = "", dates_retirees=(), graphe=None, fiches=None, agents: int = 0,
                             renommes: int = 0) -> Dict:
        rapport = {"ts": now.isoformat(timespec="seconds"), "statut": statut, "modele": self.modele,
                   "langue": f"{self.masque.code}/{self.masque.version}",
                   "lots": lots, "notes": len(notes), "faits_retenus": len(acceptes),
                   "fragments_rejetes": len(rejetes), "noeuds_crees": creees,
                   "tokens_entree_estimes": tok_in, "tokens_sortie_estimes": tok_out,
                   "duree_s": round(time.monotonic() - t0, 1), "git": git,
                   "rejets": [{"fait": f, "raison": r} for f, r in rejetes],
                   "dates_retirees": [{"fait": f, "raison": r} for f, r in dates_retirees],
                   "graphe": graphe, "fiches": fiches}
        if self.paroles_agent == "signer":
            rapport["faits_agent_signes"] = agents         # 0.10.2 : lus par le bulletin
        if renommes:                                       # 0.10.6 : noms réservés remplacés par un alias
            rapport["noeuds_renommes"] = renommes
        if self._compactage:                               # 0.10.3 : ce passage a compacté l'historique
            rapport["compactage"], self._compactage = self._compactage, None
        dossier = self.racine / "telemetrie"
        dossier.mkdir(parents=True, exist_ok=True)
        ajouter_ligne_jsonl(dossier / "consolidations.jsonl", rapport)
        return rapport


def appel_llm_hermes(effort: str = "low", timeout: float = 300.0, modele: str = "") -> AppelLLM:
    """Appel via le client auxiliaire d'Hermès, avec le fournisseur et le modèle PRINCIPAUX de
    l'agent passés explicitement : même lancée hors de la passerelle, la consolidation ne peut pas
    partir sur un autre abonnement."""
    def appeler(messages: List[Dict[str, str]]) -> str:
        from agent.auxiliary_client import call_llm, extract_content_or_reasoning
        from hermes_cli.config import load_config
        from hermes_constants import parse_reasoning_effort
        modele_cfg = (load_config() or {}).get("model") or {}
        rep = call_llm(task="exia_seed_consolidation",
                       provider=modele_cfg.get("provider") or None,
                       model=modele or modele_cfg.get("default") or None,
                       messages=messages, reasoning_config=parse_reasoning_effort(effort), timeout=timeout)
        return extract_content_or_reasoning(rep)
    return appeler


def modele_principal() -> str:
    try:
        from hermes_cli.config import load_config
        return ((load_config() or {}).get("model") or {}).get("default") or ""
    except Exception:
        return ""
