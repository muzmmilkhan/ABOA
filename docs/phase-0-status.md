# Phase 0: Foundation & Setup (Status)

Tracks deliverables from [05-Phase-Plan.md](05-Phase-Plan.md#phase-0-foundation--setup-weeks-12).

| # | Deliverable | Status | Notes |
|---|---|---|---|
| 0.1 | BRD, PRD, HLD, LLD signed off; ADRs 01–06 | 🟡 Docs + ADRs written | Needs stakeholder sign-off (BRD section 14) |
| 0.2 | Monorepo scaffold + pre-commit | ✅ Done | uv workspace (14 Python packages) + Vite/React web; ruff, mypy (strict), eslint, gitleaks hooks |
| 0.3 | GitHub repo, branch protection, CODEOWNERS, PR template | 🟡 Partial | CODEOWNERS, PR template, Dependabot added. **Branch protection must be set in GitHub settings** (see below) |
| 0.4 | Skeleton `ci.yml` (lint + unit) | ✅ Done | Python, web, and secrets-scan jobs |
| 0.5 | Sandbox accounts: LLM API, CRM dev, Google/MS test tenant, search API | ⬜ Owner action | Store credentials in a vault, never in the repo |
| 0.6 | Cloud dev accounts for AWS, Azure, GCP | ⬜ Owner action | Also run the pgvector-version spike (Phase Plan section 4, P6 risk) |
| 0.7 | Eval dataset v0: 100 emails, 30 KB docs | 🟡 21 / 100 emails, 0 / 30 docs | Seed is synthetic; add anonymised real inquiries and real product docs |

## Branch protection to configure (`main`)

- Require a pull request with at least 1 approval from CODEOWNERS
- Require status checks: `python (lint, typecheck, test)`, `web (lint, typecheck, test, build)`, `secrets scan`
- Require linear history; block force pushes and deletion

## Exit gate

- [ ] Documents approved
- [ ] CI green on scaffold (first push)
- [ ] All sandbox credentials stored in a secrets vault
