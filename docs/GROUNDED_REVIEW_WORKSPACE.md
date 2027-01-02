# Grounded Review Workspace (Phase 8C)

## 1. Purpose

The **Grounded Review** workspace provides an interactive developer interface over CodeForge AI's Phase 8A evidence context orchestrator and Phase 8B evidence-grounded AI code review pipeline.

It complements—and does **not** replace—the existing standalone **Code Review** workspace (`POST /api/review`).

---

## 2. User Workflow

1. Open **Grounded Review** from the sidebar or Command Palette (`Ctrl+K` → **Open Grounded Review**).
2. Select either **Standalone (submitted code only)** or a saved project analysis.
3. Paste submitted source code (preserving exact LF/CRLF line breaks and blank lines).
4. Optionally specify language, repository-relative file path, review focus query, or expand **Advanced context options**.
5. Click **Run Grounded Review** (or press `Ctrl+Enter`).
6. Inspect structured findings, filter locally by severity or grounding status, and click a finding to highlight validated submitted line ranges (in **Lines** view) and focus its citation references.
7. Optionally click **Load evidence details** to run a read-only Phase 8A `review-context` preview (`allow_semantic: false`) and inspect supporting snippets, candidate tests, and safe navigation links to **Preview source**, **Architecture Explorer**, **Change Impact**, or **Symbols**.

Submitted code, options, completed results, filters, and loaded evidence are preserved in memory when switching between workspaces (never written to `localStorage`).

---

## 3. Supported Review Modes & Actual Backend Contract Mapping

- **Repository-grounded mode:** `POST /api/projects/{analysis_id}/grounded-review`
- **Standalone mode:** `POST /api/review/grounded`
- **Optional read-only evidence details (explicit click only):** `POST /api/projects/{analysis_id}/review-context` (`allow_semantic: false`)
- **Optional inline source window (explicit click only):** `GET /api/projects/{analysis_id}/architecture/files/{file_id}/source`

| Backend Field (`GroundedReviewResponse`) | UI Usage | Optional? |
|---|---|---|
| `analysis_id` | Bound repository analysis context | Yes (`null` in standalone mode) |
| `status` | Header status badge (`completed`, `completed_with_warnings`, `submitted_only`) | No |
| `review_summary` | Review summary panel | No |
| `findings[].finding_id` | Finding identifier & selection key | No |
| `findings[].title` | Finding card header | No |
| `findings[].severity` | Accessible labeled severity badge & filter | No |
| `findings[].category` | Category badge | No |
| `findings[].explanation` | Expanded explanation body (plain escaped text) | No |
| `findings[].suggested_fix` | Plain escaped code block (never auto-applied) | Yes |
| `findings[].submitted_location` | Line range badge & validated **Lines** highlight | Yes |
| `findings[].evidence_ids` | Valid citation chips | No |
| `findings[].invalid_evidence_ids` | Invalid/rejected citation warning chips | No |
| `findings[].confidence` | Model-reported confidence badge | No |
| `findings[].grounding_status` | Grounding badge & filter | No |
| `findings[].validation_warnings` | Per-finding warning list | No |
| `evidence_summary` | Counts, path resolution, retrieval mode, chars, truncation reasons, semantic calls | No |
| `warnings` | Top-level context & validation warnings | No |
| `provider` | Provider/model display (no secrets) | No |
| `validation` | Valid/invalid citation counts & dropped/deduplicated finding counts | No |

> **Contract honesty note:** `GroundedReviewResponse` returns `evidence_summary` and per-finding citation IDs, not full `EvidenceItem` payloads. Full snippets are only loaded when the user explicitly clicks **Load evidence details** (read-only Phase 8A lexical preview).

---

## 4. Grounding Status Meanings

| Backend Status | UI Meaning |
|---|---|
| `repository_cited` | Valid repository evidence IDs cited (no validation errors on location/citations) |
| `submitted_code_only` | Based solely on the submitted code snippet |
| `partially_validated` | Mixed valid/invalid citations or submitted-location validation issue |
| `invalid_evidence` | Only invalid citations, or repository claim without any valid repository citation |

Citation validation checks **evidence reference existence and submitted-line bounds only**—it does **not** verify semantic entailment or confirm a bug.

---

## 5. Candidate-Test Limitations

Candidate tests displayed in the Evidence Explorer are labeled:

> Potentially relevant tests. Not executed as part of this review.

No pass/fail indicators are ever shown for unexecuted candidate tests.

---

## 6. Semantic Retrieval Behavior

Semantic retrieval is **disabled by default** (`allow_semantic: false`). Users must explicitly opt in inside **Advanced context options** when a repository is selected. Explicit **Load evidence details** calls always force `allow_semantic: false` so inspecting evidence never triggers additional external embedding requests.

---

## 7. Privacy & Security

- Submitted code and review responses are never logged to the browser console or persisted in `localStorage`.
- All model output is rendered as escaped React text/code—never raw HTML (`dangerouslySetInnerHTML`).
- Suggested fixes are never executed or automatically applied.
- Arbitrary URLs from model output are never rendered as clickable links.
- No extra network requests are fired without explicit user action.

---

## 8. Known Limitations

- `GroundedReviewResponse` does not embed full `EvidenceItem` payloads inline; inspecting snippets requires clicking **Load evidence details** (which re-runs deterministic Phase 8A lexical context assembly).
- **Symbols** navigation switches to the Symbols workspace without auto-running a search filter yet.
- Grounded reviews are held in memory only and not persisted to SQLite.
- Live OpenRouter accuracy has not been benchmarked against a labeled review dataset.
- Line highlighting is available in the read-only **Lines** preview tab rather than inside the live `<textarea>` editor.
