# TextNavigator: Verified Contract Condition Extraction

Automated analysis of supply contracts. Extracts active amounts, deadlines, and penalty rates, providing exact source citations with paragraph-level navigation. 

**The Result**: Procurement specialists verify contract conditions across multiple documents in seconds, eliminating the need to reread entire files. The system returns exact values with clickable source quotes, or explicitly states "no data" with a reason, instead of hallucinating plausible numbers.

## Core Capabilities
**Does**:
- Classifies documents by content (Contract, Signed Amendment, Proposal, Letter).
- Applies only signed, effective amendments to override base contract terms.
- Returns "no data" with a clear explanation when conditions are absent.
- Provides exact quotes and direct links to the source paragraph.
- Answers four specific domain questions + narrow free-text queries.

**Does Not (Out of Scope)**:
- OCR for scanned images without a text layer.
- Open-ended conversational chat.
- User authentication or multi-tenancy (prototype scope).
- Vector search or RAG-based retrieval.

## Architecture Pipeline
```text
File → documents.py (bytes to canonical text)
     → classify.py (document type and status by content)
     → paragraphs.py (blocks to items with exact byte offsets)
     → extractors/ (registry: amount, deadline, penalty_rate)
     → resolve.py (AUTHORITY RESOLVER: runs BEFORE any LLM)
     → queries.py (4 domain questions + narrow free-text)
     → presentation/ (FastAPI + Jinja2: table, proposals, paragraph view)
```
*Layers are strictly separated: rules know nothing about HTTP, the resolver knows nothing about the LLM, and the model does not participate in document authority selection.*

## Key Technical Decisions & Trade-offs

1. **Rules as Source of Truth, LLM as Verified Fallback**. Conditions are computed deterministically. The LLM is invoked *only* for fields missed by rules, and its output is accepted *only* if a verbatim quote is found in the source text. 
   - *Why*: An LLM-first approach would prioritize "newer" text, violating the document authority rules. 
   - *Trade-off*: New phrasing requires rule updates. E.g., "The total contract amount equals 7,650,000 rubles" triggers the LLM fallback if not explicitly pattern-matched.

2. **Value as an Object, Not Plain Text**. A value includes its status, verbatim quote, item number, and byte offsets. The value is extracted from the number associated with the condition marker, not the first number in the paragraph.
   - *Why*: Prevents reconstruction errors (e.g., parsing "Amendment No. 1. Total cost..." as "1 ruble").
   - *Trade-off*: Requires a stricter storage schema and migration logic compared to simple in-memory strings.

3. **Strict Span Verification for LLM**. Model outputs without a quote are rejected. Quotes not found verbatim in the source are rejected. Values whose digits cannot be derived from the quote are rejected.
   - *Why*: Prevents plausible but fabricated numbers, directly satisfying the "no hallucinations" criterion.
   - *Trade-off*: Adds seconds of latency per item, hence the LLM is strictly limited to fallback scenarios.

## Quality Metrics
| Metric | Target | Actual | Status |
| :--- | :--- | :--- | :--- |
| Field extraction accuracy (micro) | 1.0 | 1.0 | **PASS** |
| Verbatim citations found in source | 1.0 | 1.0 | **PASS** |
| Unsigned documents applied as changes | 0.0% | 0.0% | **PASS** |
| Values derived strictly from document text | 1.0 | 1.0 | **PASS** |

*Full report (27 metrics, 6 layers): `reports/EVAL.md`. The `make docs-check` gate enforces consistency between `README.md` and `reports/eval.json`.*

## Scalability Roadmap (100k+ Documents)
| Component | Current State | Enterprise Scale (100k+ docs) |
| :--- | :--- | :--- |
| **Storage** | SQLite in Docker volume | PostgreSQL with FTS5 and indexed `contract_no` |
| **Processing** | Full recompute on upload | Incremental updates for changed contracts only |
| **State** | In-memory / single process | Shared database, multi-user concurrency |
| **Latency** | Milliseconds (6 files) | Target p95 < 2s per contract (requires async streaming) |
| **LLM** | Synchronous fallback call | Queued with concurrency limits, hashed cache per paragraph |

*Access Control*: Currently single-user (127.0.0.1). Enterprise deployment requires `tenant_id` isolation, document-level ACLs, RBAC in the API, and audit logging. Permission filters must apply *before* candidate selection to prevent data leakage via error messages or counters.

## Quick Start

```bash
# 1. Install dependencies (Python 3.11+)
make install

# 2. Run web interface
make run  # Opens http://127.0.0.1:8000

# 3. Run headless CLI demo
make demo

# 4. Run full quality gate (ruff + mypy + pytest + eval + README sync)
make check
```
*Supported formats: TXT, PDF, DOCX (must contain a text layer; OCR is not supported). All formats are normalized to canonical text before processing.*

## Environment Variables
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `TN_CHECK_DATE` | `10.03.2026` | Date of condition verification |
| `TN_MAX_UPLOAD_BYTES` | `2 MiB` | File size limit (returns 413 if exceeded) |
| `TN_MAX_UPLOAD_FILES` | `50` | File count limit per request |
| `TN_LLM_ENABLED` | `0` | Enable LLM fallback (0 or 1) |
| `TN_LLM_PROVIDER` | `ollama` | `ollama` or `deepseek` |
| `TN_LLM_MODEL` | `qwen2.5:3b` | Local Ollama model |
| `TN_DEEPSEEK_API_KEY` | `—` | Required only if `TN_LLM_PROVIDER=deepseek` |
| `TN_DB_PATH` | `—` (in-memory) | Path to SQLite file. In Docker: `/app/data/textnavigator.db` |

## Security & Threat Model
| Threat | Mitigation | Verification |
| :--- | :--- | :--- |
| **Prompt Injection** via document text | Model sees one paragraph at a time; output is a candidate only; requires verbatim quote match. | `tests/security/test_llm_security.py` |
| **XSS** via extracted quotes | Jinja2 autoescape; only raw text is rendered. | `tests/security/test_xss.py` |
| **ReDoS** on untrusted text | Regex engines run against hostile strings with strict time budgets. | `tests/security/test_redos.py` |
| **Input Overload** | Strict limits on file size, count, and document length → HTTP 413. | `tests/security/test_input_limits.py` |
| **Path Traversal** | Filenames are metadata only; disk writes use generated UUIDs. | `tests/security/test_input_limits.py` |
| **Secret Leakage** | Configuration via environment variables only; `.env` in `.gitignore`. | `tests/security/test_secrets.py` |
| **Data Exfiltration** | Default LLM is local (`127.0.0.1`). External API calls require explicit opt-in. | `tests/security/test_llm_security.py` |

*Note: The application binds to `127.0.0.1` only. It is not exposed to the public network. Contracts remain local commercial secrets.*

## Repository Structure
```text
src/textnavigator/
  domain/              # Domain entities
  infrastructure/      # paragraphs, dates, money, percent, llm, documents, storage
  application/         # classify, resolve, queries, extractors
  presentation/        # api, schemas, templates
  cli.py, config.py
scripts/               # eval.py (metrics), docs_sync.py (README gate)
tests/                 # 489 tests: unit, integration, security, regressions
docs/                  # ASSUMPTIONS.md, EVAL.md, fixtures/
reports/               # EVAL.md, eval.json (generated by `make eval`)
```

## Known Limitations
1. **No OCR**: Scanned PDFs/images without a text layer are rejected with a clear error message.
2. **PDF Offsets**: Byte offsets are calculated against the extracted text layer, not visual page coordinates.
3. **Date Formats**: Expects `DD.MM.YYYY`. Two-digit years are interpreted as 2000s (Assumption A-07).
4. **Free-text Queries**: Limited to `[Contract Number] + [Condition Type]`. Open-ended chat is intentionally disabled.
5. **Marker Dependency**: Condition markers are explicitly defined in `extractors/`. Unconventional phrasing results in "no data" rather than a hallucinated number.

## Enterprise Adaptation & Commercial Support
This repository contains a hardened, metric-validated core engine. It is production-ready for specific, controlled document sets. 

**Need this adapted for your organization?**  
If your legal, procurement, or logistics department requires enterprise scaling (PostgreSQL migration, incremental processing, RBAC, custom condition extractors, or PDF/Excel report generation), [contact me 
