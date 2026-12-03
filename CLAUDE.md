# CLAUDE.md — Project guide

Web app that converts invoices (PDF, SAP ECC IDocs) into EN 16931 e-invoices
(ZUGFeRD / Factur-X, XRechnung and EHF = Peppol BIS Billing 3.0). User-facing text is **German**; code,
comments and identifiers are English.

## Stack (do not deviate without asking)

- Backend: Python ≥ 3.11, FastAPI, pydantic v2, SQLAlchemy 2 (PostgreSQL via psycopg 3), argon2-cffi, pdfplumber, lxml, factur-x, reportlab, saxonche (Schematron). Tests: pytest.
- Frontend: React 18 + Vite + TypeScript (strict), pnpm. Plain CSS, no UI framework.

## Architecture (keep these)

1. **One neutral model** (`backend/app/model.py`). Sources produce an `Invoice`,
   outputs consume one; sources and outputs never import each other.
2. **Money is `Decimal`**, never float. JSON carries decimals as strings.
   Totals are always computed (`compute_totals`), never taken from input.
   Printed totals from a PDF are only used for the cross-check in `validation.py`.
3. **Extraction is rule-based and data-driven.** New invoice layouts = new YAML
   file in `app/extraction/templates/`, no code change. `_generic.yaml` always
   applies; a matching layout template is merged on top.
4. **ERP access goes through adapters** implementing `ErpAdapter`
   (`app/erp/base.py`). SAP ECC is read via INVOIC02 IDoc XML files — no RFC/SDK.
   SAP field mapping lives in one `MAPPING` dict.
5. **Own companies = sellers** (several, e.g. a group of three), edited by admins
   in Verwaltung → Firmen (`settings` key `companies`, read via
   `settings.get_companies` / `get_company(session, id)`; the first is the
   default). A document is assigned by `settings.detect_company` (VAT ID, tax
   number, IBAN, keywords, name; IDocs by `EIGENUINR`). `backend/config/company.yaml`
   (git-ignored, template `company.example.yaml`) is only the fallback until
   an admin saves. Master data wins over document data.
   **Field links** (`app/field_links.py`, table `field_links`): a user clicks a
   value in the PDF preview, then the form field; the spot (box + neighbouring
   label as anchor) is stored per company and applied after the rules
   (`app/recognize.py`). Only header fields in `field_links.LINKABLE` (keep in
   sync with `LINKABLE` in `frontend/src/Workspace.tsx`).
6. **The API is stateless while editing.** The client holds invoice + source PDF
   between calls; only finished exports are persisted (`app/db.py`, table
   `documents`). `app/convert.py` is the single validate-then-build path used by
   both the API and the IDoc worker.
7. **Deployment is Docker Compose** (`compose.yaml`): frontend (nginx, only
   published port), backend, worker (same image, `python -m app.worker`), db
   (PostgreSQL), ocr (`ocr/`, PDF service:
   OCRmyPDF OCR, PDF/A-3 conversion via Ghostscript, veraPDF check).
   Network `data` is internal: worker, db and ocr have no internet. The
   IDoc, PDF and customer-master (`stammdaten`) inbox folders are mounted into worker (processing) and backend
   (admin status/retry).
   `deploy.sh` installs/updates (and installs the Checkmk local check
   `monitoring/checkmk/erechnung` when a Checkmk agent is present); overlays in `deploy/` (Caddy HTTPS, existing
   Docker proxy) are selected via `COMPOSE_FILE` in `.env`. Everything is
   namespaced by `COMPOSE_PROJECT_NAME` – never hard-code container, network,
   volume or image names (other stacks may share the host).
   Locally without Docker the backend falls back to SQLite.
8. **Export only when valid**: `convert.convert` runs the pre-check
   (`validation.py`), then `convert.check_xml` = XSD + the official Schematron
   rules (`app/schematron.py`: EN 16931, plus KoSIT XRechnung for XRechnung;
   vendored XSLT in `app/data/schematron/`). Formats live in `export/formats.py`
   (`Profile`, `build_xml`, `check_xsd`): zugferd/xrechnung = CII (`export/cii.py`),
   ehf = UBL 2.1 (`export/ubl.py`, OASIS XSD in `app/data/ubl/`, rules EN 16931 UBL
   + Peppol BIS 3). Peppol needs an EndpointID with an EAS scheme – `electronic_address`
   as "0192:…" or derived from a NO/DE VAT ID; never an e-mail. Any error → `NotExportable` (422 in
   the API, review item in the worker); if Schematron cannot run, it fails closed.
   Saxon runs in a helper process – never call `saxonche` from a request thread.
   ZUGFeRD additionally: PDF → PDF/A-3b (ocr `/pdfa`) → embed XML → veraPDF
   (`/verify`) on the finished file (`app/pdfa.py`); active whenever `OCR_URL` is
   set (`PDFA_CHECK=off` disables), fails closed when the service is down.
   After any change in `export/cii.py` run `tests/test_schematron.py` (for
   `export/ubl.py`: `tests/test_ehf.py`); element order follows the XSD. When the official rules catch something new, also add a
   German pre-check with a `field` in `validation.py` so the form can mark it.
   Mandatory fields ("*" in the form) come from `validation.required_fields`
   (returned by `/api/validate`); a new "field empty" error there must be added
   to it – `tests/test_required_fields.py` checks both directions.
9. **Every endpoint is behind login** (`app/auth.py`): `current_user` for
   normal work, `require_admin` for users/settings/audit (`app/admin.py`).
   New endpoints must take one of these dependencies; only `/api/health` and
   `/api/auth/login` are public. Writes need the `X-Requested-With: erechnung`
   header. Security-relevant actions go to the audit log (`db.audit`).
   Admin-editable configuration lives in the `settings` table (`app/settings.py`).
10. **Buyer address book** (`app/customers.py`): exports remember the buyer;
    `customers.fill` only fills *empty* fields – except entries imported from
    the SAP customer master (`source = "sap"`, `app/customer_import.py`, CSV
    keyed by customer number): with `customer_import.master_wins` they override
    what was read from a PDF, and exports never overwrite them. Text search must lower-case both
    sides – PostgreSQL's LIKE is case-sensitive, SQLite's (used in tests) is not.

11. **Automation first, review second** (`app/worker.py`, `app/review.py`):
    inbox files that pass validation are converted without user action; files
    with validation errors become review items ("Zu prüfen"), never silent
    failures. Only unreadable files go to `error/`. Scans go through
    `ocr.text_of_pdf` (OCR service) before recognition – decided **per page**
    (`PdfText.scan_pages`: no text, or image-dominated with sparse/garbled text);
    only those pages are sent (`pages=` on the service, `force` = all pages).
12. **Recognition rules must not cross lines**: use `{SEP}` between a label and
    its value in templates. Placeholders (`{AMOUNT}`, `{DATE}`, `{NUMBER}`,
    `{SEP}`) are wrapped in groups by the engine. Multi-line items use
    `lines.block_pattern`.

13. **In-app documentation** (`app/docs.py`, `app/handbuch/*.md`): the user
    manual is for every user, the system documentation only for admins (served
    by the API, never as static files; `admin-*.png` images are admin-only).
    Every new `/api` endpoint needs a German entry in `docs.DESCRIPTIONS`
    (a test enforces it). Screenshots only with invented demo data
    (`backend/scripts/demo_data.py`, `frontend/scripts/screenshots.mjs`).

14. **Countries** (`app/countries.py`, `app/data/countries.json`, ISO 3166 with
    names in eleven languages): used for the country picker (`/api/countries`),
    printed country names and foreign buyer addresses. `.gitignore` ignores only
    the runtime folders `/data/` and `/backend/data/` – keep `backend/app/data/`
    in git.

15. **Backups are in-app** (`app/backups.py`, `app/backups_api.py`, Verwaltung →
    Sicherung): ZIP of all tables (`tables/*.jsonl` + `blobs/`), written to
    `BACKUP_DIR`; the worker runs the daily schedule (`run_scheduled`).
    Restore is per part (documents, review, customers, companies, users,
    settings), "all" or picked records, with a dry-run preview, in one
    transaction, after an automatic backup of the current state; `audit_log`
    is never restored. A **new table must be added to `TABLES` and to a
    restore part** (or explicitly excluded) – `tests/test_backups.py` covers it.

## Commands

```bash
cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest   # must stay green (CI)
cd frontend && pnpm typecheck && pnpm build
cd ocr && pytest        # needs tesseract (+ deu) and ocrmypdf
```

## Not yet (see README roadmap)

Sending (e-mail/PEPPOL),
Alembic migrations, e-mail inbox, allowances/charges, SSO (Entra ID), multi-tenancy.
