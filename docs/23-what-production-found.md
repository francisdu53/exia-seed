# 23 — What production found that the benchmarks did not (0.10.3 → 0.10.6)

> *Version publique : les noms de personnes, d'entreprises et de lieux, et les informations privées, sont fictifs pour les besoins de la démonstration, mais fondés sur des cas réels ; certaines informations ont été retirées par respect de la vie privée — voir `00-AVERTISSEMENT.md`.*

*25 November – 1 December 2026. Two structural defects, both invisible on public benchmarks, both found while EXIA SEED
was running as the daily memory of a real assistant (the agent) and of a second instance. One was found by a load test, the other by the agent itself.*

---

## 1. Why this document exists

EXIA SEED had been measured on LoCoMo and LongMemEval (docs/19, docs/22). Those benchmarks replay conversations of a few
hundred exchanges into a fresh memory and ask questions. They never run a memory for weeks, pass after pass, and they
never ask the agent what it *experiences* when its memory answers. In one week, real use found:

1. **a storage growth that was quadratic in the number of consolidation passes** (§2), and
2. **a catch-all subject that a small model created by misreading one field of its instructions**, which then fed
   itself and polluted recall (§3).

Neither affects a benchmark score. Both would have broken a product.

## 2. Defect 1 — the history grew with the square of the passes

### Mechanism
After every consolidation pass, `pages/.chaine.jsonl` (the integrity register of the pages) received **one line holding
the hash of every page**, and git kept a **full copy** of that file at every commit. A line grows with the number of
pages, the file with the number of passes, and git's copies with the square of the passes. Consolidating *one exchange
per pass* (docs/20) multiplies the passes by 10 to 100: the defect became visible.

### Measured
| | Pages | Passes | Page chain | Git history before compaction |
|---|---|---|---|---|
| The agent's memory | 110 | 376 | 3 MB, 11 KB per line | 447 MB raw cumulated for this one file |
| Load test (second instance) | 2,129 | 202 | 34 MB | 1.6 GB |

Measuring per file across the agent's history found a **second contributor** the load test had not looked at: the graph
(`graphe/aretes.json`, rewritten whole at every pass) — 198 MB raw cumulated; then telemetry (40 MB) and the log.
Compacted, all of it fit in 1.2 MB: each version differs little from the previous one. So the agent was never in danger,
but a larger memory with no compaction was.

A note on method: the defect was first reported as "the disk filled up". Replayed under observation, the disk had never
been full — a RAM-backed `/tmp` had. The real defect remained; the alarm was wrong, and was corrected the same morning.

### What changed
- **0.10.3** — a pass rewrites only the pages it created, gave a fact, or whose aliases changed; index and graph use the
  pages already in memory (same output byte for byte; 2.46 s → 1.38 s per pass at 949 pages). The history is compacted
  once a week (`git gc`).
- **0.10.4** — the graph (recomputed from the pages) and telemetry (a technical log) leave git history but stay on disk;
  a disk guard pauses consolidation above 90 % (nothing is lost: raw text waits); the health report verifies the page
  chain — **nobody had ever verified it**. First verification of the agent's chain: 376 lines, 110 pages, intact.
- **0.10.5** — one chain format for both lines. The same morning, the second instance had fixed the same defect
  differently, and its design was adopted as is: a line records the pages that **differ** from the state of the
  previous line, whoever wrote them, with a rebuildable cache. The 0.10.4 design was dropped: it relied on every writer
  declaring its pages (one forgotten writer = false alarms), and its weekly full line silently absorbed manual edits.

Result: a chain line went from **11 KB to 260 bytes** on the agent's memory; on the load test, chain 34.4 → 0.3 MB and
history 1,568 → 57 MB before compaction.

## 3. Defect 2 — a subject called "new"

### How it was found
Asked by the user to reflect on its memory, the agent wrote a long usage report (§4). One of its cases: a subject titled
with a cooking recipe that contained facts about unrelated things.

### Mechanism
The consolidation instructions say: *"reuse an existing node when it is the same subject; otherwise `"nouveau": true`"*
(`nouveau` = new). The small night model sometimes wrote **`"noeud": "nouveau"`** — the word itself as the subject's
name — and nothing in the code forbade it. The page then **fed itself, twice**:
- it was listed, with all its aliases, in the catalogue of existing subjects shown to the model at every pass — so the
  model "reused" it;
- its aliases were indexed — so later fragments naming any of those things were routed to it by the code itself.

### Measured
| | Value |
|---|---|
| Facts in the catch-all page | **103** (≈ 7 % of the memory), from 12 days |
| Its aliases | **206** — no other page had more than 5 |
| Automatic recall, one week | 2nd most injected subject (10 of 60 injections); first activated subject 16 times out of 125 |

Part of the "off-topic memories" the agent reported came from there.

### What changed (0.10.6)
- `NOEUDS_RESERVES`: a reserved word (new, node, subject, true, false, null, none, unknown… in French and English) is
  never a subject name. It is replaced by the fragment's first valid alias — the subject the model meant — otherwise the
  fragment is refused with its reason. Pass telemetry counts the replacements.
- A reserved page is no longer shown to the model and its aliases attract nothing.
- The instructions say it explicitly, in both languages.

### Repairing a memory already affected: `outils/reclasser.py`
- `plan` asks a model only **where** each fact belongs — an existing subject or a named new one — with the sentence it
  came from, in batches; a reserved name is discarded and the fact asked again; the memory is not touched.
- `appliquer` moves each fact **verbatim** (same text, dates, source, speaker, signature) under the consolidation lock,
  deletes the emptied page, and updates index, graph, page chain, log and git.

On a copy of the agent's memory, two models drew the plan: the small night model filed the 103 facts into **18 coherent
subjects**; a larger model split the same material into **25** (one project cut into three). The smaller model's plan
was kept, with one adjustment by the user. Applied: 103 facts into 17 subjects (8 new), the catch-all page gone,
**1,463 facts before and after**, chain intact.

## 4. What the agent's own report taught

The report was careful in a way worth keeping as a method:
- it separated **retrieval** defects (the memory did not bring the right fact) from **usage** defects (the fact was
  there, or already in the conversation, and the agent did not use it) — and admitted its own share;
- it refused to quantify what it cannot observe ("saying this memory influenced me at 30 % would be invented");
- it described four kinds of restitution: useful, redundant with the visible conversation, off-topic, and an old
  proposal at risk of being read as the current decision.

Facts checked against the code while answering it:
- automatic recall searches from the current message **plus the subjects of the previous message if it is less than
  30 minutes old** — so it can inherit the previous theme, as the agent suspected;
- the recall log keeps, per message, the activated subjects and their scores and what was injected — not the
  intermediate candidates;
- EXIA SEED has no status for **proposed / decided / superseded** facts: the agent's own facts are signed (0.10.2), dated,
  and can be withdrawn, but a replaced decision is not marked as such.

The week's health report on the agent's memory after these versions: its own facts kept and signed 101 times in 7 days,
none lost (62 lost in the week before 0.10.2); 84 % of the user's messages covered by at least one fact; 4 % of proposed
facts refused by the citation check.

## 5. What comes next
1. **The agent's protocol, read-only, on its real messages**: the same context without memories, with the current
   automatic block, with a hand-picked selection, and with an explicit search — comparing the old recall with the
   two-memories recall of 0.10.0 (docs/22), which can decide to inject nothing. The recall engine changes only if this
   measure says so.
2. A light usage rule for the agent (consult the memory when a subject is old or a decision may have changed), decided
   by its user.
3. A status for decisions (proposed, decided, superseded).
4. Not repeating a memory that is already in the visible conversation.

## 6. Lessons
- **A small model needs hard guards on every structural field.** A field name in the instructions became a subject
  name; the code trusted it. Every name, type and reference a model writes must be checked by code.
- **A structure that feeds itself is worse than an error.** One wrong name would have been noise; listing it in the
  catalogue and indexing its aliases turned it into an attractor.
- **An integrity check that nobody runs protects nothing.** The page chain existed for two months before it was read once.
- **Count before concluding.** Two numbers in this week were first wrong and corrected the same day: "the disk is full"
  (it was a RAM-backed `/tmp`) and "117 facts" (14 of the lines counted were header references; 103 facts).
- **Ask the agent.** The most useful report of the week came from the agent describing what its memory gives it.

Tests: `test_pages_touchees_compactage.py` (16), `test_chaine_pages.py` (32), `test_noeud_reserve.py` (10),
`test_reclasser.py` (16), `test_retrait_retroactif.py` (+2). Full bench: 775 / 0.
