# TransitIQ: submission checklist

Deadline: **25 December 2026, 11:00 Asia/Dhaka** (05:00 UTC). Internal freeze: 08:00 Dhaka.
Nothing has been submitted externally. Submission itself is done by the team.

## 1. Deliverables

| # | Deliverable | Where | Status |
|---|---|---|---|
| 1 | Integrated frontend and backend | `frontend/`, `backend/`; the backend serves the built app | Done |
| 2 | Verified GitHub repository | `origin/main`; HEAD equals origin/main (see the final report, section AA) | Done |
| 3 | Final production build | `frontend/dist` (via `npm run build`); Docker image `transitiq:release` | Done |
| 4 | API contract | `docs/frontend_integration/openapi.json` (78 paths, from the running code), `examples/`, `backend/docs/api_feature_mapping.md` | Done |
| 5 | Dataset and model setup | `docs/deployment_guide.md` sections 1–3; `datasets/manifests/complete_dataset_manifest.json` | Done |
| 6 | Frontend and backend test reports | `docs/final_project_completion_report.md` sections S and T | Done |
| 7 | End-to-end test report | same report, section U; specs in `frontend/e2e/` | Done |
| 8 | Performance report | `docs/phase2b_performance_report.md`, `backend/docs/performance_investigation.md` | Done (negative result kept) |
| 9 | Research evaluation report | `docs/research/research_questions_q1_q5.md`, `docs/research/phase2b_scientific_evaluation.md`, `docs/phase_2b_hardening_completion_report.md` | Done |
| 10 | Requirements traceability matrix | `docs/requirements_traceability.md` | Done |
| 11 | User guide | `docs/user_guide.md` | Done |
| 12 | Deployment guide | `docs/deployment_guide.md` | Done |
| 13 | Offline demonstration guide | `docs/offline_demo_guide.md` | Done |
| 14 | Application screenshots | `docs/screenshots/` (desktop, tablet, phone) | Done |
| 15 | Editable presentation | `delivery/TransitIQ_presentation.pptx` (13 slides, speaker notes) | Done |
| 16 | Presentation PDF | `delivery/TransitIQ_presentation.pdf` | Done |
| 17 | Ten-minute script | `delivery/presentation_script.md` | Done |
| 18 | Bangla preparation notes | `delivery/bangla_prep_notes.md` | Done |
| 19 | Judge Q&A | `delivery/judge_qa.md` | Done |
| 20 | Submission checklist | this file | Done |
| 21 | Final project completion report | `docs/final_project_completion_report.md` | Done |
| 22 | Complete project guide (PDF, 29 pages) | `delivery/TransitIQ_Project_Guide.pdf` | Done |

## 2. Before the freeze (team)

- [ ] Read through the deck and the script once out loud; time it (target 9:30–10:00).
- [ ] Run `python scripts/start_demo.py --check` on the presentation laptop: "All checks passed."
- [ ] Pre-run the S10 and S02 Digital Twin comparisons and the Network Impact Lab what-if (`docs/offline_demo_guide.md`, section 2).
- [ ] Turn off Wi-Fi and click through all eight pages.
- [ ] Copy the operator tokens from `backend/var/demo_tokens.txt` to a private note. Never put them in a slide, a document or the repository.
- [ ] Keep the PDF and `docs/screenshots/` open as the backup.
- [ ] Charge the laptop and set it to performance mode.

## 3. Repository hygiene (verified)

- [x] No secrets committed: `backend/.env` and `backend/var/` are ignored; tokens are configured only as SHA-256 digests.
- [x] No virtual environments, `node_modules`, caches, build output or test reports committed.
- [x] The three large V2.1 tables are not in Git; their checksums are in the manifest, and the deployment guide explains how to rebuild them.
- [x] Commits are authored by the team; no tool is credited as co-author. AI assistance is disclosed in `docs/competition_compliance.md`, section 4.
- [x] No public deployment and no public repository change were made.

## 4. If the submission form asks

| Question | Answer |
|---|---|
| Problem | 05, Smart Mobility |
| Data | Real OpenStreetMap roads and hospitals; synthetic traffic calibrated to three DhaTraX approaches |
| How to run | `python scripts/start_demo.py`, then open http://127.0.0.1:8900 (or the Docker image; `docs/deployment_guide.md`) |
| Live URL | None: runs locally and offline |
| Limitations | `docs/final_project_completion_report.md`, section AB |
