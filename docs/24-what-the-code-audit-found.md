# 24 — What a code audit found: a catch-all profile and five broken promises (0.10.7 → 0.10.8)

> *Version publique : les noms de personnes, d'entreprises et de lieux, et les informations privées, sont fictifs pour les besoins de la démonstration, mais fondés sur des cas réels ; certaines informations ont été retirées par respect de la vie privée — voir `00-AVERTISSEMENT.md`.*

*2 – 3 December 2026. EXIA SEED runs as the daily memory of a real assistant (the agent) and of a second instance. After
docs/23, the user asked for a full code audit. This document says what it found, why each defect mattered, how it was
fixed and measured, and what is still open.*

---

## 1. How the audit was run

Four independent reads of the code (writing, recall, the associative graph, orchestration), each producing a report with
file and line references. Then a rule: **no defect is believed until it is reproduced by execution**, on a copy of the
agent's memory or in a throw-away container. Some announced defects could not be reproduced and are not listed here.
For each reproduced defect, we also looked for **damage already done** in the agent's real memory, read-only.

Two kinds of findings came out:

1. a **structural drift**: the user's own page had become a catch-all (§2, fixed in 0.10.7);
2. **five broken promises**: things the documentation promises the user, which the code did not do (§3 – §7, fixed in 0.10.8).

## 2. The user's page had become a catch-all (0.10.7)

### What we saw
In ten weeks, the page of the user (the node named after them) had collected **381 facts out of 1,537 (25 %)**: money,
health and appointments, administrative procedures, employment, reminders, daily life. Recall could no longer use it:
over 704 recalls, full-text search found that page 468 times, and the recall engine served it **once**.

### Why
The consolidation instructions themselves. They said that the user's *health, family, constraints and habits* "attach to
their node". A small consolidation model takes that literally and files almost everything personal there.
On copies of the agent's memory, with 24 invented messages and the agent's usual night model, **37 of 47 themed facts**
went to the user's page (three runs).

### What was done
1. **The existing page was split** with `outils/reclasser.py` (docs/23): 334 facts moved to 39 subjects (6 new), 47 kept
   (identity, close ones, character, values, life goals). No fact lost or rewritten; the page chain stays intact.
2. **The instruction was rewritten** (French and English): the user's page is their *profile and nothing else*; a personal
   fact whose theme already has a subject goes to that subject; with no such subject, the profile is fine.
3. **A guard against misspelled names.** With the new instruction, the small model sometimes invented subjects that were
   the user's name with letters added, removed or changed — and once a blend of the user's name with
   `personal_finances`. A NEW subject of one word, at most two letters away from the user's name (one if the name has five
   letters or fewer) and absent from the quoted source lines now joins the user's page, without leaving an alias there.
   A similar first name that was actually said keeps its own subject.
4. **A naming lesson.** A subject whose name looks like the user's name attracts the confusion: renaming that subject
   (its old name kept as an alias) removed the last parasite.

### Measured
On copies of the agent's memory: themed facts filed in the user's page **37 of 47 before, 1 of 76 after**; profile facts
51 of 51 kept there; no parasite subject in 5 runs. Splitting the old page moved the share of messages for which recall
served a useful memory from **33 % to 38 %** (285 judged messages; small, within the margins).

### Not solved
On an **empty memory** (a new user), the effect is weak: 5 to 6 of 16 themed facts still go to the user's page, because the
themed subjects do not exist yet, and the model creates very small subjects ("bread reminder"). Something else is needed
there — for instance a few broad themes present from the start. Nothing is decided or measured on that yet.

## 3. Promise 1 — "a note is kept" (0.10.8)

**Defect.** A registry note ("note this", the `memoire_noter` tool, the host's native memory) that the model ignored, or whose
fact was refused by the citation check, was still marked *stored* — with no page — and never proposed again.
**Damage found:** 42 of 154 notes on the agent's memory; 35 of 61 in November alone. Aggravating cause: in
one-exchange-per-pass mode (docs/20), pending notes were sent along with the next exchange, unrelated to them, and the small
model ignored them.

**Fix.** A note that yields no fact stays pending. In one-exchange-per-pass mode, pending notes go **alone**, before the
exchanges. After three passes without a fact, the note is marked `non_retenue` with its reason
(`registre.tentatives.jsonl`), and the health bulletin says so. `outils/reprendre_notes.py` puts lost notes back in the queue
(append-only line `a_reprendre`). On the agent's memory: 42 notes re-queued, **41 filed** (one fact each, no duplicate); the
last one had been truncated when it was written and will be marked `non_retenue`. Nothing was lost: the text of every note
had stayed in `registre.md`.

## 4. Promise 2 — "secrets are not stored" (0.10.8)

**Defect.** The masker missed: "the password … **is** X" with the verb far from the keyword; "password is X, note: …" (the
later colon won); the value on the next line; plurals ("passwords:"); the **body** of a private key (only the BEGIN line was
masked); links carrying a key (`#key=`, `?token=`…). And the recall and search logs (`rappel/`, `requetes/`, versioned by git)
kept the user's original message in clear — including a message announced as "don't note this: …".

**Fix.** `secrets.py` rewritten: keyword, then the first separator (`:`, `=`, "is", "est"), the next line, the whole key, the
link parameters. The logs now keep the masked message, and nothing of a message that carries a memory instruction.
Left readable on purpose: a company number, "the Wi-Fi password is on the box", "the password must be changed tomorrow".

**Damage found:** four links carrying a key in the agent's raw log, none in the recall logs (with our own detector).

## 5. Promise 3 — "forget what I just said" (0.10.8)

**Defect.** The withdrawn range was `[first, first + number_of_messages - 1]`: it counted *messages* (one or two), not
file lines. A turn of several lines was only partly withdrawn, and the end of a user's message then read as the agent's
words. And the phone's typographic apostrophe (’) disabled "efface ce que j’ai dit" and "n’écris pas ça".

**Fix.** The range counts physical lines; the detector maps ’ ʼ ‘ to '. No real case was found in the agent's memory.

## 6. Promise 4 — "an ordinary sentence is not an instruction" (0.10.8)

**Defect.** The "don't keep this" phrases were searched anywhere in the message: "I'm not keeping the old car", "the app
doesn't save quotes" or "I don't notice any difference" (in French, the same verbs) made the message **and the previous one**
disappear from memory.

**Fix (French and English).** The phrase must aim at the message: followed by "this / that / this message…", a punctuation
mark or the end, and without a subject ("I don't keep that" is a statement). Real instructions still work: "don't note
this", "don't note, it's personal", "off the record: …", "don't save it". In English, "I don't remember that" is no longer
an instruction. No real case was found in the agent's memory (1,213 turns).

## 7. Promise 5 — "a damaged page is not lost" (0.10.8)

**Defect.** A page whose YAML header could not be read (or had no `node`) was silently skipped; the next fact on that subject
created a new page **at the same path** — five facts became one. And the health bulletin stayed green when the raw-log
integrity chain was emptied: it only checked the lines present, never the folder.

**Fix.** An exact copy of the damaged page goes to `pages/.abimees/`, and the page is read in degraded mode (node taken from
the file name, facts kept; aliases and summary missing until repaired by hand). The bulletin now compares the chain with
the folder, and reports lost or rejected notes and damaged pages.

## 8. Tests and deployment

- `tests/test_consigne_profil.py` (12 checks) and `tests/test_promesses_0108.py` (52 checks) replay each audited case — and
  the ordinary sentences that must **not** trigger an instruction.
- Full bench: 44 suites, 840 checks, 0 failure, in Hermès 0.21.3 and 0.23.4, in throw-away containers.
- Equivalence on a copy of the agent's memory: identical searches, recalls, pages, index and model calls (0.10.8); the only
  difference in 0.10.7 is the consolidation instruction, which is the change itself.
- Both instances run 0.10.8 since 3 December 2026.

## 9. Still open

Found by the audit, not fixed yet (less serious, nothing observed in real use): an exchange that always fails blocks the
queue behind it; a crash between renaming a raw batch and writing its chain line; `outils/fiches.py` reads pages before
taking the lock; unreadable settings fall back to defaults. Recall quality itself is a separate study, not concluded.

## 10. What we take from it

- **A memory makes promises** ("noted", "forgotten", "not stored"). Each promise needs a test that replays the exact way a
  real user phrases it — phone apostrophe included — and a test of the sentences that must *not* trigger it.
- **Silent failure is the worst failure.** Three of these defects lost information without any signal. Each fix comes with
  a line in the health bulletin.
- **Instructions written for a large model are read literally by a small one.** "Attach health to their node" built a
  catch-all in ten weeks.
