# 25 — The FCM as the scaling layer: what holds when the memory grows (0.11.0)

> *Version publique : les noms de personnes, d'entreprises et de lieux, et les informations privées, sont fictifs pour les besoins de la démonstration, mais fondés sur des cas réels ; certaines informations ont été retirées par respect de la vie privée — voir `00-AVERTISSEMENT.md`.*

*3 December 2026. The user's question: the wiki's index grows; Karpathy's LLM-wiki pattern falls back on retrieval
(embeddings, RAG) when it gets too big; the FCM was designed to avoid that. Does it hold at 600 pages, or after two
years? Everything below was measured without a model, on copies, except the replay of §5 (the agent's own night model).*

---

## 1. Why the question matters

On the agent's memory: 129 pages and 1,592 facts after eleven weeks, about 12 new pages a week, no slowdown. At that pace,
two years means about 1,300 pages and 15,000 facts. Two things depend on finding the right subject among them:

- **writing**: at each pass, the consolidation model is shown the list of existing subjects so that it files a fact in a
  page that exists; that list grows with the memory, costs tokens at every pass, and a small model files worse in a long list;
- **reading**: whatever later serves the agent (recall, search, "doors") starts by finding the subjects of a message.

Earlier measurements (docs/19, docs/22) said the FCM added nothing at 130 pages. That is true — and beside the point: the
FCM was meant for large memories, where it had never been measured on its own.

## 2. Protocol

Fixed before running. Four ways to rank the subjects of a message:

1. **words**: the entry cascade (names, aliases, concept fields, full text), as used by the search tool;
2. **text (BM25)**: the best BM25 score among each page's facts;
3. **FCM, original rule**: A ← sigmoid(W·A + I) until equilibrium, read above the resting state — the input *adds* to what
   a node receives from its neighbours. (The FCM in service clamps input nodes to their value and stops after three
   iterations; a weak input then pulls a node *below* its rest. That is the defect found by the audit, docs/24.)
4. **text + FCM**: reciprocal rank fusion of 2 and 3 (k = 60) — no weight, no tuning.

Ground truths, never a model's judgement:

- **reading**: LongMemEval (public), 26 questions whose answer sessions produced facts; the right pages are those holding
  facts from those sessions;
- **writing**: the 142 choices a larger model (Terra) made with the *full* list in docs/19 (81 sessions);
- **the agent's memory**: for 253 real messages, the page where consolidation later filed a fact drawn from that message,
  provided that page existed that morning.

Sizes: 130, 300, 600, 1,300 pages (three random draws each; the needed pages always kept) and the whole fused memory.

## 3. Reading: is the right page in the first 3?

| Pages | Words | Text (BM25) | FCM | **Text + FCM** |
|---|---|---|---|---|
| 150 | 85 % | 81 % | 85 % | **88 %** |
| 300 | 78 % | 76 % | 79 % | **91 %** |
| 600 | 60 % | 71 % | 74 % | **82 %** |
| 1,300 | 47 % | 63 % | 71 % | **77 %** |
| 2,239 | 31 % | 58 % | 50 % | **73 %** |

First 5 at 2,239 pages: text 65 %, FCM 77 %, fusion 81 %. Neither the text nor the FCM holds alone; their fusion does.
Adding the FCM *after* the words (the way the cascade did it) changes nothing: the words fill the top places first.

**The agent's memory, diluted.** Its pages of each morning (125 in median) plus 470 LongMemEval pages translated into
French; same 253 real messages.

| First 3 | Alone (125 pages) | Diluted (595 pages) |
|---|---|---|
| Words | 52 % | 38 % |
| Text (BM25) | 65 % | 50 % |
| FCM | 57 % | 48 % |
| **Text + FCM** | **65 %** | **63 %** |

## 4. Writing: are the larger model's choices in the targeted list?

Share of Terra's choices found among the K best subjects of each message (union over the session):

| Pages | Text, K = 10 | Text + FCM, K = 10 | Text, K = 30 | Text + FCM, K = 30 |
|---|---|---|---|---|
| 130 | 99 % | 98 % | 100 % | 100 % |
| 600 | 89 % | 97 % | 99 % | 99 % |
| 1,300 | 81 % | 91 % | 93 % | 99 % |
| 2,129 | 73 % | **85 %** | 88 % | **99 %** |

On the agent itself (observer mode, 6 November – 3 December, old ranking): 232 of 240 placements into an existing page
were in the targeted list (median list: 16 subjects instead of 129). The misses were rule pages, which are found by
situation, not by words — 0.11.0 always shows them.

## 5. Replay of two real days (0.11.0, the agent's night model, on a copy)

Two days of the agent's real exchanges, consolidated twice from the same starting copy: full list against targeted list
(30 subjects per message, plus rule pages and the user's page).

| Two days | Full list | Targeted list |
|---|---|---|
| Facts filed | 105 | 104 |
| Tokens read by the model | 360,381 | **282,102 (−22 %)** |
| New pages | 17 | **6** |
| Facts refused at the citation check | 9 | 6 |
| Placements into an existing page found in the list | — | 44 / 44 |
| Facts filed in the user's page | 14 | 20 |

On one day the two agree on 20 of 21 source lines. On the other, the full list scattered one story into 13 tiny pages
(one per character); the targeted list made one page — the structure the agent's real memory ended up with. The higher
count in the user's page is within the run-to-run variability of the small model seen the same day, but two days are not
enough to say so: it is watched.

## 6. Cost

At 2,719 nodes and 11,816 edges: the FCM's original rule reaches equilibrium in 11 iterations, **1.1 ms** (median);
BM25 0.6 ms; the entry cascade 3.6 ms. The ranking stays far below the 50 ms budget.

## 7. What changed in 0.11.0

- `MoteurCreux.propager_origine`: the original rule, *next to* `propagate`, which is unchanged — automatic recall still
  uses it; changing it without measuring recall on its own benchmark made the agent speak more often wrongly (docs/24).
- `rappel.classer_sujets`: the text + FCM fusion, ties broken by name so that a ranking replays identically.
- The observer uses it; setting `catalogue_cible_k` (0 = off): the consolidation model only sees the k best subjects of
  each message, plus rule pages and the user's and agent's pages. Names the model gives still resolve against all pages;
  a selection failure falls back to the full list.
- Test: `tests/test_fcm_origine_011.py` (15 checks). Full bench: 45 suites, 855 checks, 0 failure.

## 8. Limits

- 26 questions; LongMemEval pages are thin (1.7 facts per page against 12 on the agent); its conversations are separate
  lives, easier to tell apart than the subjects of one person's life a year from now.
- The translated pages of §3 tell other lives: an optimistic dilution.
- Rankings with equal scores vary by a few points from one run to the next.
- Reading-side use (what the agent is served) is not changed in 0.11.0: it belongs to the next layer, measured end to end.

## 9. What we take from it

- Karpathy's wiki needs a retrieval step when the index grows. That step does not have to be vectors: **text and an
  associative map, fused**, keep the right subject within reach as the memory grows sixteen-fold.
- The FCM earns its place **at scale**, and only with its original rule. At 130 pages it is invisible; at 2,000 it is what
  keeps the search standing.
