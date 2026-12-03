"""Admin API for backups: list, create, schedule, download, upload, inspect, restore, delete."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import backups
from .auth import require_admin
from .backups import BackupConfig, BackupError, BackupInfo, Contents, RestorePlan, RestoreRequest
from .db import User, audit, get_session, get_setting, put_setting

router = APIRouter(prefix="/api/backups", tags=["backups"])

MAX_UPLOAD = 2 * 1024 * 1024 * 1024  # 2 GB


class BackupStatus(BaseModel):
    config: BackupConfig
    timezone: str
    directory: str
    last_auto: dict | None = None  # result of the last automatic backup
    backups: list[BackupInfo]


class NewBackup(BaseModel):
    note: str = ""


class Created(BaseModel):
    filename: str


def _fail(exc: BackupError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("", response_model=BackupStatus)
def list_backups(_: User = Depends(require_admin), session: Session = Depends(get_session)) -> BackupStatus:
    status = get_setting(session, backups.STATUS_KEY) or {}
    return BackupStatus(
        config=backups.get_config(session),
        timezone=str(backups.timezone()),
        directory=str(backups.backup_dir()),
        last_auto=status.get("last"),
        backups=backups.list_backups(),
    )


@router.put("/config", response_model=BackupConfig)
def backup_config(
    body: BackupConfig, admin: User = Depends(require_admin), session: Session = Depends(get_session)
) -> BackupConfig:
    put_setting(session, backups.CONFIG_KEY, body.model_dump(), admin.username)
    audit(session, admin.username, "backup.config", **body.model_dump())
    session.commit()
    return body


@router.post("", response_model=Created)
def create_backup(
    body: NewBackup, admin: User = Depends(require_admin), session: Session = Depends(get_session)
) -> Created:
    note = " · ".join(x for x in (body.note.strip()[:150], admin.username) if x)
    try:
        name = backups.create("manual", note)
    except BackupError as exc:
        raise _fail(exc) from exc
    audit(session, admin.username, "backup.create", file=name)
    session.commit()
    return Created(filename=name)


@router.post("/upload", response_model=Created)
async def upload_backup(
    file: UploadFile = File(...), admin: User = Depends(require_admin), session: Session = Depends(get_session)
) -> Created:
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Datei zu groß (höchstens 2 GB).")
    try:
        name = backups.store_upload(data)
    except BackupError as exc:
        raise _fail(exc) from exc
    audit(session, admin.username, "backup.upload", file=name, original=(file.filename or "")[:255])
    session.commit()
    return Created(filename=name)


@router.get("/{filename}/download")
def download_backup(
    filename: str, admin: User = Depends(require_admin), session: Session = Depends(get_session)
) -> FileResponse:
    try:
        path = backups.resolve(filename)
    except BackupError as exc:
        raise _fail(exc) from exc
    audit(session, admin.username, "backup.download", file=filename)
    session.commit()
    return FileResponse(path, media_type="application/zip", filename=filename)


@router.get("/{filename}/contents", response_model=Contents)
def backup_contents(filename: str, _: User = Depends(require_admin)) -> Contents:
    try:
        return backups.inspect(filename)
    except BackupError as exc:
        raise _fail(exc) from exc


@router.post("/{filename}/restore", response_model=RestorePlan)
def restore_backup(
    filename: str,
    body: RestoreRequest,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
) -> RestorePlan:
    """`dry_run: true` = preview only; otherwise the current state is backed up first."""
    session.commit()  # end the read transaction of the login check (SQLite: the restore writes)
    try:
        plan = backups.restore(filename, body, admin.username)
    except BackupError as exc:
        raise _fail(exc) from exc
    if not body.dry_run:
        session.expire_all()
        audit(
            session,
            admin.username,
            "backup.restore",
            file=filename,
            parts=list(plan.parts),
            date_from=body.date_from.isoformat() if body.date_from else None,
            date_to=body.date_to.isoformat() if body.date_to else None,
            pre_backup=plan.pre_backup,
            records={p: v.records[:50] for p, v in plan.parts.items() if v.records},
        )
        session.commit()
    return plan


@router.delete("/{filename}")
def delete_backup(filename: str, admin: User = Depends(require_admin), session: Session = Depends(get_session)) -> dict:
    try:
        backups.delete_backup(filename)
    except BackupError as exc:
        raise _fail(exc) from exc
    audit(session, admin.username, "backup.delete", file=filename)
    session.commit()
    return {"ok": True}
