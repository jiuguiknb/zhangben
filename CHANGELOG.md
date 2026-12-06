# Changelog

## Unreleased — 2026-12-06

- Added immutable transaction correction, reversal, restoration and history APIs with UI actions.
- Added CSV import preview, column mapping, duplicate warnings, explicit confirmation and reversible batch posting.
- Added same-currency and cross-currency transfer entry in the web client.

- Added Phase 0 architecture, database, API, decision and development plan documents.
- Added FastAPI/PostgreSQL/Alembic starter with Decimal money rules and ledger-oriented models.
- Added account opening balances, categories, income/expense entries, transfers, refunds and reconciliation endpoints.
- Added a single-user APP_SECRET API gate, transaction filters and current-month Dashboard totals with refund-aware net spending.
- Added responsive React PWA shell, server URL/access-key settings, and Capacitor Android GitHub Actions APK build workflow.
- Updated the web build to Vite 8 with Node 24 for the current maintained toolchain.
- Added Docker Compose foundation and local-only port binding.
- Added domain unit tests and smoke-checked Python syntax, PWA worker syntax, manifest JSON and pure money/ledger rules locally.
- Full container, dependency-backed backend test suite, Web build and Android build remain unverified on this workstation; GitHub Actions has not yet run.
