# GGF LLM Systems Case v2.0 — Report / Rapor

> Fill this document after completing all 4 phases of the evaluation.
> Degerlendirmenin 4 fazini tamamladiktan sonra bu dokumani doldurun.

---

## Candidate Information / Aday Bilgileri

- **Name / Isim:** `matin`
- **Date / Tarih:** `2026-02-27`
- **Time Spent / Harcanan Sure:** `~12-16h (estimated)`

---

## 1. Approach / Yaklasim

_Describe your overall approach to solving this case. / Bu case'i cozmek icin genel yaklasiminizi aciklayin._

### Phase 1: RAG Strategy / RAG Stratejisi

_How did you implement BM25, hybrid retrieval, and AST-aware chunking?_
_BM25, hibrit geri getirme ve AST-duyarli parcalamayi nasil uyguladiniz?_

Implemented a multi-strategy retrieval pipeline with keyword, BM25, embedding, and hybrid retrieval options.  
Focused on improving patch grounding by:
- reducing context corruption (raw code context, no artificial line labels),
- preserving suggested-file focus in retrieval queries,
- and prioritizing exact file snapshots in critical retry paths.

AST-aware chunking and fixed chunking are both available; current eval runs primarily use fixed strategy for stability.

### Phase 2: Prompt Engineering / Prompt Muhendisligi

_How did you structure CoT templates and structured output? What model did you use?_
_CoT sablonlarini ve yapilandirilmis ciktiyi nasil yapilandirdiniz? Hangi modeli kullandiniz?_

Prompting was hardened around patch validity and minimal edits:
- strict unified-diff only rules,
- explicit constraints against line-label artifacts (`L12:` style),
- explicit export behavior guidance (named exports),
- retry prompts with bounded, structured failure guidance instead of raw noisy logs.

Model used: OpenAI-compatible endpoint with `Qwen2.5-Coder-7B-Instruct`.

### Phase 3: Fine-Tuning Strategy / Fine-Tuning Stratejisi

_How did you curate training data? What hyperparameters did you choose and why?_
_Egitim verilerini nasil duzenlediniz? Hangi hiperparametreleri secdiniz ve neden?_

Fine-tuning pipeline components are present (data curation, trainer, evaluator), but full production fine-tune run and comparison report are pending final submission run.

Planned approach:
- validate JSONL quality,
- enforce reproducible train/val split,
- run base vs fine-tuned comparison on all tasks,
- document hyperparameters + rationale in this report.

### Phase 4: Analytics Approach / Analitik Yaklasim

_How did you design experiments and analyze failures?_
_Deneyleri nasil tasarladiniz ve hatalari nasil analiz ettiniz?_

Failure analysis workflow is based on pipeline stage attribution:
- `retrieval_miss`,
- `generation_error`,
- `apply_failure`,
- `build_failure`,
- `check_failure`.

Main observed pattern so far: `apply_failure` from malformed/over-broad diffs, followed by `build_failure` when fuzzy apply partially introduces syntactic corruption.

### Key Decisions / Temel Kararlar

_What were the most important technical decisions you made?_
_Aldiginiz en onemli teknik kararlar nelerdi?_

1. Removed context formatting that induced diff corruption (line-number injection).
2. Added bounded retries with cleaner feedback loops.
3. Hardened fuzzy apply to tolerate common model path/hunk mistakes.
4. Avoided broad evaluator bypass behavior in favor of clearer failure surfacing.

---

## 2. Results / Sonuclar

### Overall Summary / Genel Ozet

| Metric | Value |
|--------|-------|
| Total Tasks | 10 |
| Passed | `4` (verified individually: task_01..task_04) |
| Failed | `6` (not yet validated/passed end-to-end in final sweep) |
| Pass Rate | `40%` (current verified snapshot, not final) |
| Total Time (seconds) | `TBD (run full eval once before submission)` |

Consistency note: multi-run results were not fully stable across repeated executions. Improving run-to-run consistency (prompt determinism, patch robustness, retry strategy) is planned future work.

### Retrieval Metrics / Geri Getirme Metrikleri

_Results from `ggf-case metrics`:_

| Metric | Value |
|--------|-------|
| Precision@5 | `TBD` |
| Recall@5 | `TBD` |
| MRR | `TBD` |
| NDCG@5 | `TBD` |
| Hit Rate | `TBD` |
| Retrieval Strategy | `keyword / hybrid (experimentation in progress)` |

### Per-Task Results / Gorev Bazinda Sonuclar

| Task | Phase | Status | Duration | Notes |
|------|-------|--------|----------|-------|
| task_01 - Pause Toggle | Phase 2 | PASS | ~6s | Verified |
| task_02 - Input Remap | Phase 2 | PASS | ~8-12s | Verified after patch/apply hardening |
| task_03 - Score Combo | Phase 2 | PASS | ~8-9s | Verified |
| task_04 - Enemy Patrol | Phase 1 | PASS | ~27s | Verified |
| task_05 - Save V2 | Phase 1 | TBD | TBD | Pending |
| task_06 - Difficulty Speed | Phase 3 | TBD | TBD | Pending |
| task_07 - Event Log | Phase 3 | TBD | TBD | Pending |
| task_08 - Cooldown | Phase 3 | TBD | TBD | Pending |
| task_09 - Deterministic RNG | Phase 4 | TBD | TBD | Pending |
| task_10 - Settings Validation | Phase 4 | TBD | TBD | Pending |

### Phase Check Results / Faz Kontrol Sonuclari

_Output from phase check scripts:_

| Phase | Passed | Total | Score |
|-------|--------|-------|-------|
| Phase 1: RAG | TBD | TBD | TBD /30 |
| Phase 2: Prompting | Partial | TBD | TBD /20 |
| Phase 3: Fine-Tuning | TBD | TBD | TBD /30 |
| Phase 4: Analytics | TBD | TBD | TBD /20 |
| **Total** |  |  | **TBD /100** |

---

## 3. Failure Analysis / Hata Analizi

_For each failing task, classify the failure and describe root cause._
_Her basarisiz gorev icin hatayi siniflandirin ve kok nedeni aciklayin._

### Failure Summary / Hata Ozeti

| Task | Failure Category | Root Cause |
|------|-----------------|------------|
| task_02 (earlier runs) | `build_failure` | duplicate/stacked edits after retry without clean source reset |
| task_04 (earlier runs) | `apply_failure` | malformed diff hunks, incorrect cross-file context, out-of-range anchors |

### Detailed Analysis / Detayli Analiz

#### Task: task_04

**Failure Category:** `apply_failure`

**Root Cause:**  
Model generated invalid hunk context (wrong anchor regions, occasional declaration leakage between files).  
Fuzzy apply could not reliably map these hunks.

**Retrieval Quality Assessment:**  
Relevant files were generally retrieved (`gameState.ts`, `enemyAI.ts`, `index.ts`), but patch fidelity degraded under noisy retry feedback.

**Suggested Fix:**  
Use bounded retry guidance, exact file snapshots for suggested files, and stricter patch sanity checks before apply.

---

## 4. Fine-Tuning Results / Fine-Tuning Sonuclari

### Training Data Statistics / Egitim Verisi Istatistikleri

| Metric | Value |
|--------|-------|
| Total Examples | `TBD` |
| Valid Examples | `TBD` |
| Train Size | `TBD` |
| Val Size | `TBD` |
| Avg Input Tokens | `TBD` |
| Avg Output Tokens | `TBD` |

### Hyperparameters / Hiperparametreler

| Parameter | Value | Rationale |
|-----------|-------|-----------|
| Model | `TBD` | finalize after run |
| Epochs | `TBD` | tune for quality vs overfit |
| Batch Size | `TBD` | based on token budget |
| Learning Rate Multiplier | `TBD` | selected by validation trend |
| Suffix | `TBD` | job tracking |

### Base vs Fine-Tuned Comparison / Temel vs Fine-Tuned Karsilastirma

| Task | Base Model | Fine-Tuned | Change |
|------|-----------|------------|--------|
| task_01 | TBD | TBD | TBD |
| task_02 | TBD | TBD | TBD |
| task_03 | TBD | TBD | TBD |
| task_04 | TBD | TBD | TBD |
| task_05 | TBD | TBD | TBD |
| task_06 | TBD | TBD | TBD |
| task_07 | TBD | TBD | TBD |
| task_08 | TBD | TBD | TBD |
| task_09 | TBD | TBD | TBD |
| task_10 | TBD | TBD | TBD |
| **Pass Rate** | TBD | TBD | TBD |

---

## 5. Experiment Results / Deney Sonuclari

### Experiment Design / Deney Tasarimi

_What configurations did you compare? (e.g., keyword vs hybrid retrieval)_
_Hangi konfigurasyonlari karsilastirdiniz?_

| Variant | Description | Config |
|---------|-------------|--------|
| A | Keyword retrieval baseline | `retrieval_strategy=keyword` |
| B | Hybrid retrieval | `retrieval_strategy=hybrid` |

### Statistical Results / Istatistiksel Sonuclar

| Metric | Variant A | Variant B | t-stat | p-value | Significant? |
|--------|-----------|-----------|--------|---------|-------------|
| Pass Rate | TBD | TBD | TBD | TBD | TBD |

### Conclusion / Sonuc

Pending final experiment runs.

---

## 6. Improvements Made / Yapilan Iyilestirmeler

_List the improvements you made to the baseline solution._
_Baseline cozume yaptiginiz iyilestirmeleri listeleyin._

### Phase 1: RAG
1. Improved retrieval context quality to reduce patch corruption.
2. Added/used hybrid retrieval path and retrieval strategy controls.
3. Strengthened suggested-file grounding for eval tasks.

### Phase 2: Prompting
1. Tightened patch format rules and export behavior constraints.
2. Implemented bounded retry guidance with cleaner failure feedback.

### Phase 3: Fine-Tuning
1. Curation/training/evaluation modules present in solution skeleton.
2. Pending full fine-tune execution and quantitative comparison.
3. Pending hyperparameter rationale documentation from final run.

### Phase 4: Analytics
1. Failure categorization framework integrated into evaluation analysis.
2. Root-cause patterns tracked from apply/build/check stages.

---

## 7. What I Would Do with More Time / Daha Fazla Zamanla Ne Yapardim

_If you had another 8-12 hours, what would you improve?_
_8-12 saat daha olsaydi neyi iyilestirirdiniz?_

1. Run full `run-eval` multiple seeds to stabilize pass rate.
2. Complete fine-tune run + base vs tuned comparison.
3. Execute A/B experiment with statistical significance in Phase 4.
4. Tune retrieval/chunking strategy by per-task error attribution.
5. Improve consistency across repeated runs (reduce non-deterministic patch variation).

---

## 8. LLM / Model Information / LLM / Model Bilgisi

| Parameter / Parametre | Value / Deger |
|-----------|-------|
| Model / Model | `Qwen2.5-Coder-7B-Instruct` |
| Base URL / Temel URL | `http://localhost:8000/v1` |
| Temperature / Sicaklik | `0.0-0.2 (task dependent)` |
| Max Tokens / Maks Token | `4096` |
| Embedding Model (if used) / Embedding Modeli (kullanildiysa) | `all-MiniLM-L6-v2` |
| Vector DB (if used) / Vektor DB (kullanildiysa) | `Qdrant (optional)` |
| Fine-tuned Model ID (if created) / Fine-tuned Model ID (olusturulduysa) | `TBD` |

---

## 9. Environment / Ortam

| Component / Bilesen | Version / Surum |
|-----------|---------|
| OS / Isletim Sistemi | |
| Node.js | |
| Python | |
| Docker (if used / kullanildiysa) | |
