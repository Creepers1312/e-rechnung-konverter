"""In-app backups: create, list, inspect and restore – completely or only selected records.

A backup is a ZIP file in `BACKUP_DIR` (`erechnung_<date>_<time>_<kind>.zip`):

- `manifest.json`: format, app version, time, kind, note, row count per table
- `tables/<table>.jsonl`: one JSON object per row
- `blobs/<table>/<id>/<column>`: binary columns (archived files, original PDFs)

The format is written with SQLAlchemy, independent of PostgreSQL/SQLite and their
versions, so a backup can be read and restored record by record by the app itself.
Login sessions are not backed up (a restore logs nobody out); the audit log is backed
up but never restored (it is evidence, not data).

Restore follows these rules (see CLAUDE.md "Restore & consistency"):

1. Units instead of single fields: an archive entry = row incl. file; a company = entry
   in the `companies` setting + its field links; a user = row (password hash only on request).
2. Matching by stable keys: archive entries / review items by id (and invoice number +
   time, otherwise it is a different record), customers by `lookup_key`, users by user
   name, companies by id, settings by key. Present → set to the backup's state, missing →
   added. Records that were not selected stay as they are.
3. Links are reported in the preview (review item → archive entry, field links → company).
4. Conflicts abort instead of overwriting (no active admin left, VAT ID used by another company).
5. Preview first (`dry_run`): what would be replaced / added / removed / unchanged.
6. All or nothing: one transaction, checked before commit (`_check_result`).
7. Way back: before every real restore the current state is backed up automatically.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from sqlalchemy import Date, DateTime, Engine, LargeBinary, Numeric, Table, delete, func, insert, select, update
from sqlalchemy.engine import Connection

from .db import (
    AuditEntry,
    Customer,
    Document,
    FieldLink,
    LoginSession,
    ReviewItem,
    Setting,
    User,
    get_engine,
    get_setting,
    put_setting,
)

log = logging.getLogger("erechnung.backup")

FORMAT = 1
APP = "erechnung"
FILE_RE = re.compile(r"^erechnung_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:-\d+)?_(auto|manual|upload)\.zip$")
Kind = Literal["auto", "manual", "upload"]

TABLES: list[Table] = [
    User.__table__,  # type: ignore[list-item]
    Setting.__table__,  # type: ignore[list-item]
    Customer.__table__,  # type: ignore[list-item]
    Document.__table__,  # type: ignore[list-item]
    ReviewItem.__table__,  # type: ignore[list-item]
    FieldLink.__table__,  # type: ignore[list-item]
    AuditEntry.__table__,  # type: ignore[list-item]
]
TABLE_BY_NAME = {t.name: t for t in TABLES}

CONFIG_KEY = "backup"  # schedule (admin setting)
STATUS_KEY = "backup_status"  # last automatic backup / last result
# settings that can be restored (others are runtime status or the backup schedule itself)
SETTING_LABELS = {
    "idoc": "SAP-IDoc-Eingang",
    "pdf_inbox": "PDF-Eingang",
    "customer_import": "Kundenstamm-Import",
}
PARTS = ("documents", "review", "customers", "companies", "users", "settings")
PART_LABELS = {
    "documents": "Archiv",
    "review": "Zu prüfen",
    "customers": "Käufer-Adressbuch",
    "companies": "Firmen",
    "users": "Benutzer",
    "settings": "Einstellungen",
}
Part = Literal["documents", "review", "customers", "companies", "users", "settings"]


class BackupError(Exception):
    """Shown to the user as is (German). `status` is the HTTP status for the API."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --- configuration ------------------------------------------------------------


class BackupConfig(BaseModel):
    enabled: bool = True
    time: str = Field("02:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")  # local time (APP_TIMEZONE)
    keep: int = Field(14, ge=1, le=365)  # automatic backups to keep (manual ones are never deleted)


def backup_dir() -> Path:
    return Path(os.environ.get("BACKUP_DIR", "./data/backups"))


def timezone() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("APP_TIMEZONE") or os.environ.get("STATS_TZ") or "Europe/Berlin")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def config_defaults() -> BackupConfig:
    cfg = BackupConfig()
    raw_time = os.environ.get("BACKUP_TIME", "")
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", raw_time):
        cfg.time = raw_time
    with suppress(ValueError):
        cfg.keep = min(365, max(1, int(os.environ.get("BACKUP_KEEP", os.environ.get("BACKUP_KEEP_DAYS", "14")))))
    return cfg


def get_config(session: Any) -> BackupConfig:
    stored = get_setting(session, CONFIG_KEY)
    return BackupConfig.model_validate(stored) if stored else config_defaults()


# --- writing ------------------------------------------------------------------


def _encode(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _decode(table: Table, column: str, value: Any, read_blob: Callable[[str], bytes]) -> Any:
    if value is None:
        return None
    col_type = table.c[column].type
    if isinstance(col_type, LargeBinary):
        return read_blob(value["$blob"])
    if isinstance(col_type, DateTime):
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    if isinstance(col_type, Date):
        return date.fromisoformat(value)
    if isinstance(col_type, Numeric):
        return Decimal(value)
    return value


@contextmanager
def _lock(directory: Path) -> Iterator[None]:
    """One backup or restore at a time – across backend and worker (shared folder)."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError("Es läuft bereits eine Sicherung oder Wiederherstellung.", 409) from None
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _new_name(directory: Path, kind: Kind, now: datetime) -> str:
    stamp = now.astimezone(timezone()).strftime("%Y-%m-%d_%H-%M-%S")
    name, n = f"erechnung_{stamp}_{kind}.zip", 1
    while (directory / name).exists():
        name, n = f"erechnung_{stamp}-{n}_{kind}.zip", n + 1
    return name


def _write(conn: Connection, target: Path, manifest: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for table in TABLES:
            pk = next(iter(table.primary_key.columns)).name
            blob_cols = [c.name for c in table.columns if isinstance(c.type, LargeBinary)]
            n = 0
            # rows go to a temporary file first: a ZIP entry cannot stay open while blobs are added
            with tempfile.TemporaryFile(dir=target.parent) as out:
                result = conn.execution_options(yield_per=200).execute(select(table).order_by(table.c[pk]))
                for row in result.mappings():
                    data = {k: _encode(v) for k, v in row.items()}
                    for col in blob_cols:
                        if row[col] is not None:
                            name = f"blobs/{table.name}/{row[pk]}/{col}"
                            zf.writestr(zipfile.ZipInfo(name), row[col], compress_type=zipfile.ZIP_STORED)
                            data[col] = {"$blob": name}
                    out.write(json.dumps(data, ensure_ascii=False).encode("utf-8") + b"\n")
                    n += 1
                out.seek(0)
                with zf.open(f"tables/{table.name}.jsonl", "w", force_zip64=True) as entry:
                    while chunk := out.read(1 << 20):
                        entry.write(chunk)
            counts[table.name] = n
        manifest = {**manifest, "tables": counts}
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return counts


def create(kind: Kind, note: str = "", *, engine: Engine | None = None, directory: Path | None = None) -> str:
    """Write a backup, return its file name. Raises BackupError if it fails."""
    from . import __version__

    engine = engine or get_engine()
    directory = directory or backup_dir()
    with _lock(directory):
        now = datetime.now(UTC)
        name = _new_name(directory, kind, now)
        part = directory / f".{name}.part"
        manifest = {
            "app": APP,
            "format": FORMAT,
            "version": __version__,
            "created_at": now.isoformat(),
            "kind": kind,
            "note": note[:200],
        }
        try:
            with engine.connect() as conn:  # one consistent snapshot on PostgreSQL (REPEATABLE READ)
                if engine.dialect.name == "postgresql":
                    conn = conn.execution_options(isolation_level="REPEATABLE READ")
                with conn.begin():
                    counts = _write(conn, part, manifest)
            part.replace(directory / name)  # a half-written file never looks like a backup
        except BackupError:
            raise
        except Exception as exc:
            part.unlink(missing_ok=True)
            log.exception("backup failed")
            raise BackupError(f"Sicherung fehlgeschlagen: {exc}", 500) from exc
    log.info("backup %s written (%s)", name, ", ".join(f"{k} {v}" for k, v in counts.items()))
    return name


# --- listing ------------------------------------------------------------------


class BackupInfo(BaseModel):
    filename: str
    kind: str
    created_at: datetime
    note: str = ""
    size: int
    version: str = ""
    tables: dict[str, int] = Field(default_factory=dict)
    error: str = ""  # unreadable file


def _read_manifest(zf: zipfile.ZipFile) -> dict:
    try:
        manifest = json.loads(zf.read("manifest.json"))
    except (KeyError, ValueError) as exc:
        raise BackupError("Keine Sicherung des E-Rechnung Konverters (manifest.json fehlt).") from exc
    if manifest.get("app") != APP:
        raise BackupError("Keine Sicherung des E-Rechnung Konverters.")
    if int(manifest.get("format", 0)) > FORMAT:
        raise BackupError("Die Sicherung stammt von einer neueren Version – bitte zuerst die App aktualisieren.")
    return manifest


def info(path: Path) -> BackupInfo:
    st = path.stat()
    kind = FILE_RE.match(path.name).group(1) if FILE_RE.match(path.name) else "?"
    try:
        with zipfile.ZipFile(path) as zf:
            m = _read_manifest(zf)
        return BackupInfo(
            filename=path.name,
            kind=kind,
            created_at=datetime.fromisoformat(m["created_at"]),
            note=m.get("note", ""),
            size=st.st_size,
            version=m.get("version", ""),
            tables=m.get("tables", {}),
        )
    except (BackupError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        return BackupInfo(
            filename=path.name,
            kind=kind,
            created_at=datetime.fromtimestamp(st.st_mtime, UTC),
            size=st.st_size,
            error=str(exc) or "Datei unlesbar",
        )


def list_backups(directory: Path | None = None) -> list[BackupInfo]:
    """All backups in the folder, newest first – also files copied in by hand."""
    directory = directory or backup_dir()
    if not directory.is_dir():
        return []
    items = [info(p) for p in directory.iterdir() if p.is_file() and FILE_RE.match(p.name)]
    return sorted(items, key=lambda b: (b.created_at, b.filename), reverse=True)


def resolve(filename: str, directory: Path | None = None) -> Path:
    if not FILE_RE.match(filename or ""):
        raise BackupError("Ungültiger Dateiname.")
    path = (directory or backup_dir()) / filename
    if not path.is_file():
        raise BackupError("Sicherung nicht gefunden.", 404)
    return path


def delete_backup(filename: str, directory: Path | None = None) -> None:
    resolve(filename, directory).unlink()


def prune(keep: int, directory: Path | None = None) -> list[str]:
    """Delete the oldest automatic backups beyond `keep`. Manual and uploaded ones stay."""
    autos = [b for b in list_backups(directory) if b.kind == "auto"]
    removed = []
    for b in autos[keep:]:
        (directory or backup_dir()).joinpath(b.filename).unlink(missing_ok=True)
        removed.append(b.filename)
    if removed:
        log.info("removed %d old automatic backup(s)", len(removed))
    return removed


def store_upload(data: bytes, directory: Path | None = None) -> str:
    """Save an uploaded backup file (e.g. from the old server) after checking it."""
    directory = directory or backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".upload-", suffix=".part", delete=False) as fh:
        fh.write(data)
        tmp = Path(fh.name)
    try:
        try:
            with zipfile.ZipFile(tmp) as zf:
                manifest = _read_manifest(zf)
                if zf.testzip() is not None:
                    raise BackupError("Die Datei ist beschädigt.")
        except zipfile.BadZipFile as exc:
            raise BackupError("Keine gültige Sicherungsdatei (ZIP).") from exc
        created = datetime.fromisoformat(manifest["created_at"])
        name = _new_name(directory, "upload", created)
        tmp.replace(directory / name)
        return name
    finally:
        tmp.unlink(missing_ok=True)


# --- reading a backup ---------------------------------------------------------


class Snapshot:
    """The rows of one backup file, decoded to Python values (blobs are read lazily)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self._zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise BackupError("Die Sicherungsdatei ist beschädigt.") from exc
        self.manifest = _read_manifest(self._zf)
        self._rows: dict[str, list[dict]] = {}

    def close(self) -> None:
        self._zf.close()

    def __enter__(self) -> Snapshot:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def raw(self, table: str) -> list[dict]:
        """Rows as stored (dates as text, blobs as references) – cheap, for listings."""
        if table not in self._rows:
            try:
                data = self._zf.read(f"tables/{table}.jsonl").decode("utf-8")
            except KeyError:
                data = ""
            self._rows[table] = [json.loads(line) for line in data.splitlines() if line.strip()]
        return self._rows[table]

    def decoded(self, table: str, row: dict, columns: set[str]) -> dict:
        """One row ready for INSERT: only columns the database has today."""
        t = TABLE_BY_NAME[table]
        return {k: _decode(t, k, v, self._zf.read) for k, v in row.items() if k in columns}

    def setting(self, key: str) -> dict | None:
        row = next((r for r in self.raw("settings") if r["key"] == key), None)
        return row["value"] if row else None

    def companies(self) -> list[dict]:
        value = self.setting("companies") or {}
        return [c for c in value.get("items", []) if c.get("id")]


def _short(value: Any, limit: int = 80) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Contents(BaseModel):
    """What a backup contains – for the selection dialog."""

    filename: str
    created_at: datetime
    kind: str
    note: str
    version: str
    documents: list[dict]
    review: list[dict]
    customers: list[dict]
    companies: list[dict]
    users: list[dict]
    settings: list[dict]
    audit_entries: int


def inspect(filename: str, directory: Path | None = None) -> Contents:
    path = resolve(filename, directory)
    with Snapshot(path) as snap:
        m = snap.manifest
        return Contents(
            filename=filename,
            created_at=datetime.fromisoformat(m["created_at"]),
            kind=m.get("kind", ""),
            note=m.get("note", ""),
            version=m.get("version", ""),
            documents=[
                {
                    "id": d["id"],
                    "created_at": d["created_at"],
                    "invoice_number": d["invoice_number"],
                    "buyer_name": d.get("buyer_name", ""),
                    "seller_name": d.get("seller_name", ""),
                    "profile": d.get("profile", ""),
                    "grand_total": d.get("grand_total"),
                    "currency": d.get("currency", ""),
                }
                for d in reversed(snap.raw("documents"))
            ],
            review=[
                {
                    "id": r["id"],
                    "created_at": r["created_at"],
                    "status": r.get("status", ""),
                    "invoice_number": r.get("invoice_number", ""),
                    "buyer_name": r.get("buyer_name", ""),
                    "source_name": r.get("source_name", ""),
                }
                for r in reversed(snap.raw("review_items"))
            ],
            customers=[
                {
                    "key": c["lookup_key"],
                    "name": c.get("name", ""),
                    "erp_id": (c.get("party") or {}).get("erp_id", ""),
                    "city": ((c.get("party") or {}).get("address") or {}).get("city", ""),
                    "source": c.get("source", ""),
                }
                for c in sorted(snap.raw("customers"), key=lambda c: (c.get("name") or "").lower())
            ],
            companies=[
                {
                    "id": c["id"],
                    "name": (c.get("seller") or {}).get("name", ""),
                    "vat_id": (c.get("seller") or {}).get("vat_id", ""),
                    "field_links": sum(1 for f in snap.raw("field_links") if f.get("company_id") == c["id"]),
                }
                for c in snap.companies()
            ],
            users=[
                {"username": u["username"], "role": u.get("role", ""), "active": bool(u.get("active", True))}
                for u in sorted(snap.raw("users"), key=lambda u: u["username"].lower())
            ],
            settings=[{"key": k, "label": label} for k, label in SETTING_LABELS.items() if snap.setting(k) is not None],
            audit_entries=len(snap.raw("audit_log")),
        )


# --- restore ------------------------------------------------------------------


class Selection(BaseModel):
    """Single records per part; a part without a list is restored completely."""

    documents: list[int] | None = None
    review: list[int] | None = None
    customers: list[str] | None = None
    companies: list[str] | None = None
    users: list[str] | None = None
    settings: list[str] | None = None
    keep_passwords: bool = True  # existing users keep today's password


class RestoreRequest(BaseModel):
    parts: list[Part]
    select: Selection = Field(default_factory=Selection)
    # archive: only entries created in this period (instead of / in addition to single ones)
    date_from: date | None = None
    date_to: date | None = None
    dry_run: bool = False


class PartPlan(BaseModel):
    replaced: int = 0
    added: int = 0
    removed: int = 0
    unchanged: int = 0
    records: list[str] = Field(default_factory=list)  # labels of changed records (shortened)


class RestorePlan(BaseModel):
    filename: str
    parts: dict[str, PartPlan]
    warnings: list[str] = Field(default_factory=list)
    dry_run: bool
    pre_backup: str = ""  # backup of the state before the restore

    @property
    def total(self) -> PartPlan:
        t = PartPlan()
        for p in self.parts.values():
            t.replaced, t.added, t.removed, t.unchanged = (
                t.replaced + p.replaced,
                t.added + p.added,
                t.removed + p.removed,
                t.unchanged + p.unchanged,
            )
        return t


MAX_RECORDS = 200  # labels per part in the plan / audit log


@dataclass
class _Ctx:
    conn: Connection
    snap: Snapshot
    plan: RestorePlan
    dry: bool
    columns: dict[str, set[str]] = field(default_factory=dict)

    def cols(self, table: Table) -> set[str]:
        if table.name not in self.columns:
            self.columns[table.name] = {c.name for c in table.columns}
        return self.columns[table.name]

    def count(self, part: str, kind: str, label: str = "") -> None:
        p = self.plan.parts.setdefault(part, PartPlan())
        setattr(p, kind, getattr(p, kind) + 1)
        if label and kind != "unchanged" and len(p.records) < MAX_RECORDS:
            p.records.append(_short(label))

    def warn(self, text: str) -> None:
        if text not in self.plan.warnings:
            self.plan.warnings.append(text)


def _comparable(table: Table, row: dict, columns: set[str], skip: tuple[str, ...] = ()) -> dict:
    out = {}
    for k in columns:
        if k in skip or k not in row:
            continue
        v = row[k]
        if isinstance(table.c[k].type, DateTime) and isinstance(v, datetime) and v.tzinfo is None:
            v = v.replace(tzinfo=UTC)
        out[k] = v
    return out


def _same(table: Table, current: dict, backup: dict, columns: set[str], skip: tuple[str, ...] = ()) -> bool:
    return _comparable(table, current, columns, skip) == _comparable(table, backup, columns, skip)


def _iso_day(value: str) -> date:
    return datetime.fromisoformat(value).astimezone(timezone()).date()


def _same_record(current: dict, backup: dict) -> bool:
    """Same id, but is it the same archive entry / review item? (ids can be reused after a reset)"""
    cur_at = current["created_at"]
    if isinstance(cur_at, datetime) and cur_at.tzinfo is None:
        cur_at = cur_at.replace(tzinfo=UTC)
    return (current.get("invoice_number") or "") == (backup.get("invoice_number") or "") and cur_at == backup[
        "created_at"
    ]


def _restore_rows(
    ctx: _Ctx,
    part: str,
    table: Table,
    wanted: list[dict] | None,
    *,
    label: Callable[[dict], str],
    match: Literal["id", "lookup_key"],
    remove_missing: bool,
    skip_compare: tuple[str, ...] = (),
) -> None:
    """Archive, review items, customers: set selected (or all) rows to the backup's state."""
    columns = ctx.cols(table)
    rows = wanted if wanted is not None else ctx.snap.raw(table.name)
    before = [k for (k,) in ctx.conn.execute(select(table.c[match]))] if remove_missing else []
    seen: set[Any] = set()
    for raw in rows:
        b = ctx.snap.decoded(table.name, raw, columns)
        key = b[match]
        cur = ctx.conn.execute(select(table).where(table.c[match] == key)).mappings().first()
        if cur is not None and match == "id" and not _same_record(dict(cur), b):
            # the id now belongs to another record: bring the backup's one back under a new id
            ctx.count(part, "added", label(b))
            if not ctx.dry:
                ctx.conn.execute(insert(table).values({k: v for k, v in b.items() if k != "id"}))
            continue
        seen.add(key)
        if cur is None:
            ctx.count(part, "added", label(b))
            if not ctx.dry:
                values = dict(b)
                if match != "id" and ctx.conn.execute(select(table.c.id).where(table.c.id == b["id"])).first():
                    values.pop("id")  # id taken by another record
                ctx.conn.execute(insert(table).values(values))
        elif _same(table, dict(cur), b, columns, skip_compare):
            ctx.count(part, "unchanged")
        else:
            ctx.count(part, "replaced", label(b))
            if not ctx.dry:
                values = {k: v for k, v in b.items() if k not in ("id", match)}
                ctx.conn.execute(update(table).where(table.c[match] == key).values(values))
    for key in before:
        if key in seen:
            continue
        cur = ctx.conn.execute(select(table).where(table.c[match] == key)).mappings().first()
        if cur is not None:
            ctx.count(part, "removed", label(dict(cur)))
            if not ctx.dry:
                ctx.conn.execute(delete(table).where(table.c[match] == key))


def _doc_label(d: dict) -> str:
    return f"{d.get('invoice_number') or 'ohne Nummer'} – {d.get('buyer_name') or ''}".strip(" –")


def _restore_documents(ctx: _Ctx, req: RestoreRequest) -> None:
    rows = ctx.snap.raw("documents")
    chosen: list[dict] | None = None
    if req.select.documents is not None or req.date_from or req.date_to:
        ids = set(req.select.documents or [])
        by_id = {r["id"]: r for r in rows}
        for missing in ids - set(by_id):
            ctx.warn(f"Archiv-Eintrag {missing} ist in der Sicherung nicht enthalten.")
        in_range = [
            r
            for r in rows
            if (req.date_from or req.date_to)
            and (not req.date_from or _iso_day(r["created_at"]) >= req.date_from)
            and (not req.date_to or _iso_day(r["created_at"]) <= req.date_to)
        ]
        chosen = [by_id[i] for i in sorted(ids & set(by_id))] + [r for r in in_range if r["id"] not in ids]
    _restore_rows(
        ctx,
        "documents",
        Document.__table__,  # type: ignore[arg-type]
        chosen,
        label=_doc_label,
        match="id",
        remove_missing=chosen is None,
    )
    if chosen is None and ctx.plan.parts.get("documents", PartPlan()).removed:
        ctx.warn("Das ganze Archiv wird auf den Stand der Sicherung gesetzt – neuere Archiv-Einträge werden entfernt.")


def _restore_review(ctx: _Ctx, req: RestoreRequest) -> None:
    rows = ctx.snap.raw("review_items")
    chosen = None
    if req.select.review is not None:
        by_id = {r["id"]: r for r in rows}
        for missing in set(req.select.review) - set(by_id):
            ctx.warn(f"Prüf-Eintrag {missing} ist in der Sicherung nicht enthalten.")
        chosen = [by_id[i] for i in req.select.review if i in by_id]
    _restore_rows(
        ctx,
        "review",
        ReviewItem.__table__,  # type: ignore[arg-type]
        chosen,
        label=lambda r: f"{r.get('invoice_number') or r.get('source_name') or 'Eintrag'} ({r.get('status', '')})",
        match="id",
        remove_missing=chosen is None,
    )
    # link: a finished review item points to its archive entry
    docs = Document.__table__
    for r in chosen if chosen is not None else rows:
        doc_id = r.get("document_id")
        if doc_id and not ctx.conn.execute(select(docs.c.id).where(docs.c.id == doc_id)).first():
            restored_too = "documents" in req.parts
            if not restored_too:
                ctx.warn(
                    f"Prüf-Eintrag „{r.get('invoice_number') or r['id']}“ verweist auf Archiv-Eintrag {doc_id}, "
                    "den es heute nicht gibt – bei Bedarf im Archiv mit auswählen."
                )


def _restore_customers(ctx: _Ctx, req: RestoreRequest) -> None:
    rows = ctx.snap.raw("customers")
    chosen = None
    if req.select.customers is not None:
        by_key = {r["lookup_key"]: r for r in rows}
        for missing in set(req.select.customers) - set(by_key):
            ctx.warn(f"Käufer „{missing}“ ist in der Sicherung nicht enthalten.")
        chosen = [by_key[k] for k in req.select.customers if k in by_key]
    _restore_rows(
        ctx,
        "customers",
        Customer.__table__,  # type: ignore[arg-type]
        chosen,
        label=lambda c: c.get("name") or c["lookup_key"],
        match="lookup_key",
        remove_missing=chosen is None,
        skip_compare=("id",),
    )


def _restore_companies(ctx: _Ctx, req: RestoreRequest, by: str) -> None:
    """A company = its entry in the `companies` setting + its field links."""
    settings = Setting.__table__
    links = FieldLink.__table__
    backup = ctx.snap.companies()
    if not backup:
        raise BackupError("Die Sicherung enthält keine Firmen.")
    cur_row = ctx.conn.execute(select(settings.c.value).where(settings.c.key == "companies")).first()
    current: list[dict] = list((cur_row[0] or {}).get("items", [])) if cur_row else []
    by_id = {c["id"]: c for c in backup}
    ids = req.select.companies if req.select.companies is not None else list(by_id)
    for missing in set(ids) - set(by_id):
        ctx.warn(f"Firma „{missing}“ ist in der Sicherung nicht enthalten.")
    ids = [i for i in ids if i in by_id]
    result = [dict(c) for c in current]
    for cid in ids:
        b = by_id[cid]
        name = (b.get("seller") or {}).get("name") or cid
        vat = _vat(b)
        clash = next((c for c in result if c.get("id") != cid and vat and _vat(c) == vat), None)
        if clash:
            raise BackupError(
                f"Firma „{name}“ kann nicht übernommen werden: die USt-IdNr. {vat} gehört heute zur Firma "
                f"„{(clash.get('seller') or {}).get('name') or clash.get('id')}“.",
                409,
            )
        b_links = [f for f in ctx.snap.raw("field_links") if f.get("company_id") == cid]
        c_links = [dict(r) for r in ctx.conn.execute(select(links).where(links.c.company_id == cid)).mappings()]
        link_cols = ctx.cols(links) - {"id", "updated_at"}
        same_links = sorted(
            (json.dumps(_comparable(links, ctx.snap.decoded("field_links", f, link_cols), link_cols), default=str))
            for f in b_links
        ) == sorted(json.dumps(_comparable(links, f, link_cols), default=str) for f in c_links)
        i = next((n for n, c in enumerate(result) if c.get("id") == cid), None)
        if i is None:
            result.append(b)
            ctx.count("companies", "added", name)
        elif result[i] == b and same_links:
            ctx.count("companies", "unchanged")
        else:
            result[i] = b
            ctx.count("companies", "replaced", name)
        if not ctx.dry:
            ctx.conn.execute(delete(links).where(links.c.company_id == cid))
            for f in b_links:
                values = ctx.snap.decoded("field_links", f, ctx.cols(links))
                values.pop("id", None)
                ctx.conn.execute(insert(links).values(values))
    if req.select.companies is None:  # completely: companies that are not in the backup go
        for c in current:
            if c.get("id") not in by_id:
                ctx.count("companies", "removed", (c.get("seller") or {}).get("name") or c.get("id", ""))
                result = [x for x in result if x.get("id") != c.get("id")]
                if not ctx.dry:
                    ctx.conn.execute(delete(links).where(links.c.company_id == c.get("id")))
    if not result:
        raise BackupError("Nach der Wiederherstellung gäbe es keine Firma mehr.", 409)
    if not ctx.dry:
        _put(ctx.conn, "companies", {"items": result}, by)


def _vat(company: dict) -> str:
    return ((company.get("seller") or {}).get("vat_id") or "").replace(" ", "").upper()


def _put(conn: Connection, key: str, value: dict, by: str) -> None:
    settings = Setting.__table__
    now = datetime.now(UTC)
    if conn.execute(select(settings.c.key).where(settings.c.key == key)).first():
        conn.execute(update(settings).where(settings.c.key == key).values(value=value, updated_by=by, updated_at=now))
    else:
        conn.execute(insert(settings).values(key=key, value=value, updated_by=by, updated_at=now))


def _restore_settings(ctx: _Ctx, req: RestoreRequest, by: str) -> None:
    settings = Setting.__table__
    keys = req.select.settings if req.select.settings is not None else list(SETTING_LABELS)
    for key in keys:
        if key not in SETTING_LABELS:
            continue
        b = ctx.snap.setting(key)
        if b is None:
            if req.select.settings is not None:
                ctx.warn(f"Die Einstellung „{SETTING_LABELS[key]}“ ist in der Sicherung nicht enthalten.")
            continue
        cur = ctx.conn.execute(select(settings.c.value).where(settings.c.key == key)).first()
        if cur is not None and cur[0] == b:
            ctx.count("settings", "unchanged")
            continue
        ctx.count("settings", "replaced" if cur is not None else "added", SETTING_LABELS[key])
        if not ctx.dry:
            _put(ctx.conn, key, b, by)


def _restore_users(ctx: _Ctx, req: RestoreRequest) -> None:
    users = User.__table__
    columns = ctx.cols(users)
    rows = ctx.snap.raw("users")
    by_name = {r["username"].lower(): r for r in rows}
    if req.select.users is not None:
        names = [n.lower() for n in req.select.users]
        for missing in set(names) - set(by_name):
            ctx.warn(f"Benutzer „{missing}“ ist in der Sicherung nicht enthalten.")
        names = [n for n in names if n in by_name]
    else:
        names = list(by_name)
        if not any(r.get("role") == "admin" and r.get("active", True) for r in rows):
            raise BackupError("Die Benutzer der Sicherung enthalten keinen aktiven Administrator – nicht übernommen.")
    if req.select.keep_passwords:
        ctx.warn("Vorhandene Benutzer behalten ihr heutiges Passwort; neu angelegte bekommen das aus der Sicherung.")
    skip = ("id", "last_login_at", "created_at") + (("password_hash",) if req.select.keep_passwords else ())
    for name in names:
        b = ctx.snap.decoded("users", by_name[name], columns)
        cur = ctx.conn.execute(select(users).where(func.lower(users.c.username) == name)).mappings().first()
        if cur is None:
            ctx.count("users", "added", b["username"])
            if not ctx.dry:
                values = dict(b)
                if ctx.conn.execute(select(users.c.id).where(users.c.id == b["id"])).first():
                    values.pop("id")
                ctx.conn.execute(insert(users).values(values))
        elif _same(users, dict(cur), b, columns, skip):
            ctx.count("users", "unchanged")
        else:
            ctx.count("users", "replaced", b["username"])
            if not ctx.dry:
                values = {k: v for k, v in b.items() if k not in skip}
                ctx.conn.execute(update(users).where(users.c.id == cur["id"]).values(values))
    if req.select.users is None:
        for cur in ctx.conn.execute(select(users)).mappings():
            if cur["username"].lower() not in by_name:
                ctx.count("users", "removed", cur["username"])
                if not ctx.dry:
                    ctx.conn.execute(delete(users).where(users.c.id == cur["id"]))
    if not ctx.dry:  # whoever no longer exists or is locked is logged out
        sessions = LoginSession.__table__
        active = select(users.c.id).where(users.c.active.is_(True))
        ctx.conn.execute(delete(sessions).where(sessions.c.user_id.not_in(active)))


def _check_result(conn: Connection) -> None:
    """Before commit: the result must be consistent, otherwise everything is rolled back."""
    users = User.__table__
    problems = []
    admins = conn.scalar(
        select(func.count()).select_from(users).where(users.c.role == "admin", users.c.active.is_(True))
    )
    if not admins:
        problems.append("es gäbe keinen aktiven Administrator mehr")
    dup = conn.execute(
        select(func.lower(users.c.username)).group_by(func.lower(users.c.username)).having(func.count() > 1)
    ).first()
    if dup:
        problems.append(f"der Benutzername „{dup[0]}“ wäre doppelt")
    settings = Setting.__table__
    row = conn.execute(select(settings.c.value).where(settings.c.key == "companies")).first()
    ids = [c.get("id") for c in ((row[0] if row else None) or {}).get("items", [])]
    if len(ids) != len(set(ids)):
        problems.append("Firmen-Kennungen wären doppelt")
    if problems:
        reason = "; ".join(problems)
        raise BackupError(f"Wiederherstellung abgebrochen – das Ergebnis wäre nicht stimmig: {reason}", 409)


SEQUENCE_TABLES = ("users", "customers", "documents", "review_items", "field_links", "audit_log")


def _fix_sequences(conn: Connection) -> None:
    """PostgreSQL: rows inserted with their old id – move the id counters past them."""
    if conn.dialect.name != "postgresql":
        return
    for name in SEQUENCE_TABLES:
        highest = f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {name}), 1)"
        conn.exec_driver_sql(f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), {highest})")


def restore(
    filename: str,
    req: RestoreRequest,
    by: str,
    *,
    engine: Engine | None = None,
    directory: Path | None = None,
) -> RestorePlan:
    """Preview (`dry_run`) or carry out a restore. Raises BackupError (nothing changed) on conflicts."""
    engine = engine or get_engine()
    directory = directory or backup_dir()
    parts = [p for p in PARTS if p in set(req.parts)]
    if not parts:
        raise BackupError("Bitte mindestens einen Teil zum Wiederherstellen wählen.")
    for p in parts:
        sel = getattr(req.select, p)
        if sel is not None and not sel and not (p == "documents" and (req.date_from or req.date_to)):
            raise BackupError(f"{PART_LABELS[p]}: bitte mindestens einen Eintrag wählen.")
    if req.date_from and req.date_to and req.date_from > req.date_to:
        raise BackupError("Ungültiger Zeitraum.")
    path = resolve(filename, directory)

    pre_backup = ""
    if not req.dry_run:  # way back: the current state first
        pre_backup = create("manual", f"vor Wiederherstellung aus {filename}", engine=engine, directory=directory)

    plan = RestorePlan(filename=filename, parts={p: PartPlan() for p in parts}, dry_run=req.dry_run)
    plan.pre_backup = pre_backup
    with Snapshot(path) as snap, _lock(directory) if not req.dry_run else _nolock(), engine.connect() as conn:
        trans = conn.begin()
        try:
            ctx = _Ctx(conn=conn, snap=snap, plan=plan, dry=req.dry_run)
            steps: dict[str, Callable[[], None]] = {
                "users": lambda: _restore_users(ctx, req),
                "settings": lambda: _restore_settings(ctx, req, by),
                "companies": lambda: _restore_companies(ctx, req, by),
                "customers": lambda: _restore_customers(ctx, req),
                "documents": lambda: _restore_documents(ctx, req),
                "review": lambda: _restore_review(ctx, req),
            }
            for p in parts:
                steps[p]()
            if req.dry_run:
                trans.rollback()
            else:
                _check_result(conn)
                _fix_sequences(conn)
                trans.commit()
        except BaseException:
            if trans.is_active:
                trans.rollback()
            raise
    if not req.dry_run:
        t = plan.total
        log.info(
            "restored from %s: %s (%d replaced, %d added, %d removed)",
            filename,
            ", ".join(parts),
            t.replaced,
            t.added,
            t.removed,
        )
    return plan


@contextmanager
def _nolock() -> Iterator[None]:
    yield


# --- schedule (run by the worker) ---------------------------------------------


def run_scheduled(session: Any, now: datetime | None = None, directory: Path | None = None) -> str | None:
    """Daily automatic backup once the local time has passed the configured time. Returns the file name."""
    cfg = get_config(session)
    if not cfg.enabled:
        return None
    local = (now or datetime.now(UTC)).astimezone(timezone())
    hour, minute = map(int, cfg.time.split(":"))
    if local.time() < time(hour, minute):
        return None
    status = get_setting(session, STATUS_KEY) or {}
    today = local.date().isoformat()
    if status.get("last_auto_day") == today:
        return None
    result: dict[str, Any] = {"at": datetime.now(UTC).isoformat()}
    name = None
    try:
        name = create("auto", "tägliche Sicherung", directory=directory, engine=session.get_bind())
        prune(cfg.keep, directory)
        result.update(ok=True, file=name)
    except BackupError as exc:
        if exc.status == 409:  # another backup/restore is running: try again next round
            return None
        result.update(ok=False, error=str(exc))
        log.error("automatic backup failed: %s", exc)
    put_setting(session, STATUS_KEY, {**status, "last_auto_day": today, "last": result}, "worker")
    session.commit()
    return name


# --- command line -------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """`python -m app.backups create [Notiz]` | `list` | `restore <Datei>` (everything)."""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        if args[:1] == ["create"]:
            print(create("manual", " ".join(args[1:]) or "Kommandozeile"))
        elif args[:1] == ["list"]:
            for b in list_backups():
                print(f"{b.filename}  {b.size / 1e6:8.1f} MB  {b.note or b.error}")
        elif args[:1] == ["restore"] and len(args) == 2:
            plan = restore(args[1], RestoreRequest(parts=list(PARTS)), "Kommandozeile")  # type: ignore[arg-type]
            t = plan.total
            print(f"wiederhergestellt: {t.replaced} ersetzt, {t.added} neu, {t.removed} entfernt")
            print(f"vorheriger Stand gesichert in {plan.pre_backup}")
        else:
            print(main.__doc__)
            return 2
    except BackupError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
