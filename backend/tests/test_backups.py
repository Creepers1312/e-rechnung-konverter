"""In-app backups: create, list, inspect, restore everything or selected records (app/backups.py)."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import backups
from app.auth import hash_password
from app.backups import BackupError, RestoreRequest, Selection
from app.db import AuditEntry, Customer, Document, FieldLink, ReviewItem, Setting, User, get_engine, put_setting


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return get_engine(f"sqlite:///{tmp_path}/backup-test.db")


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / "backups"
    monkeypatch.setenv("BACKUP_DIR", str(d))
    return d


def _doc(number: str, buyer: str, day: int, content: bytes = b"%PDF-1.7 demo") -> Document:
    return Document(
        created_at=datetime(2026, 11, day, 10, 0, tzinfo=UTC),
        source="manual",
        profile="zugferd",
        invoice_number=number,
        buyer_name=buyer,
        seller_name="Beispiel GmbH",
        grand_total=Decimal("119.00"),
        currency="EUR",
        invoice={"number": number},
        filename=f"{number}.pdf",
        media_type="application/pdf",
        content=content,
    )


def _company(cid: str, name: str, vat: str) -> dict:
    return {"id": cid, "seller": {"name": name, "vat_id": vat}, "payment": {}, "keywords": []}


@pytest.fixture
def data(engine: Engine) -> sessionmaker[Session]:
    make = sessionmaker(engine, expire_on_commit=False)
    with make() as s:
        s.add_all(
            [
                User(username="chef", password_hash=hash_password("passwort-alt-123"), role="admin"),
                User(username="anna", password_hash=hash_password("passwort-anna-12"), role="user"),
                _doc("RE-1", "Kunde Eins", 3),
                _doc("RE-2", "Kunde Zwei", 4),
                _doc("RE-3", "Kunde Drei", 5),
                Customer(lookup_key="erp:100", name="Kunde Eins", party={"name": "Kunde Eins", "erp_id": "100"}),
                Customer(lookup_key="name:kunde zwei", name="Kunde Zwei", party={"name": "Kunde Zwei"}),
                ReviewItem(source="pdf", profile="zugferd", invoice_number="RE-9", invoice={}, pdf=b"%PDF scan"),
                FieldLink(company_id="alloys", field="number", x0=1, top=2, x1=3, bottom=4, anchor_text="Rechnung"),
                AuditEntry(username="chef", action="login"),
            ]
        )
        put_setting(
            s,
            "companies",
            {"items": [_company("alloys", "Alloys GmbH", "DE111"), _company("semis", "Semis", "DE222")]},
            "t",
        )
        put_setting(s, "idoc", {"enabled": True, "profile": "zugferd", "interval_seconds": 10}, "t")
        s.commit()
    return make


def _restore(engine: Engine, name: str, **kw: object) -> backups.RestorePlan:
    return backups.restore(name, RestoreRequest(**kw), "test", engine=engine)  # type: ignore[arg-type]


def test_backup_file_contains_all_tables_and_files(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", "Test", engine=engine)
    assert backups.FILE_RE.match(name)
    with zipfile.ZipFile(folder / name) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["tables"] == {
            "users": 2,
            "settings": 2,
            "customers": 2,
            "documents": 3,
            "review_items": 1,
            "field_links": 1,
            "audit_log": 1,
        }
        assert "sessions" not in manifest["tables"]  # restoring logs nobody out
        assert zf.read("blobs/documents/1/content") == b"%PDF-1.7 demo"
    [info] = backups.list_backups()
    assert (info.filename, info.kind, info.note, info.error) == (name, "manual", "Test", "")


def test_contents_lists_records_for_selection(engine: Engine, data: sessionmaker, folder: Path) -> None:
    c = backups.inspect(backups.create("manual", engine=engine))
    assert [d["invoice_number"] for d in c.documents] == ["RE-3", "RE-2", "RE-1"]  # newest first
    assert [u["username"] for u in c.users] == ["anna", "chef"]
    assert [x["id"] for x in c.companies] == ["alloys", "semis"]
    assert c.companies[0]["field_links"] == 1
    assert [x["key"] for x in c.settings] == ["idoc"]
    assert {x["key"] for x in c.customers} == {"erp:100", "name:kunde zwei"}


def test_restore_single_deleted_document_and_nothing_else(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.delete(s.scalar(select(Document).where(Document.invoice_number == "RE-2")))
        s.scalar(select(Document).where(Document.invoice_number == "RE-3")).buyer_name = "geändert"
        s.add(_doc("RE-4", "Neu", 6))
        s.commit()

    preview = _restore(engine, name, parts=["documents"], select=Selection(documents=[2]), dry_run=True)
    assert preview.parts["documents"].added == 1 and preview.parts["documents"].records == ["RE-2 – Kunde Zwei"]
    with data() as s:  # the preview changes nothing
        assert s.scalar(select(func.count()).select_from(Document)) == 3

    plan = _restore(engine, name, parts=["documents"], select=Selection(documents=[2]))
    assert plan.pre_backup and plan.pre_backup in {b.filename for b in backups.list_backups()}
    with data() as s:
        docs = {d.invoice_number: d for d in s.scalars(select(Document))}
        assert set(docs) == {"RE-1", "RE-2", "RE-3", "RE-4"}
        assert docs["RE-2"].content == b"%PDF-1.7 demo" and docs["RE-2"].id == 2
        assert docs["RE-2"].created_at.replace(tzinfo=UTC) == datetime(2026, 11, 4, 10, 0, tzinfo=UTC)
        assert docs["RE-3"].buyer_name == "geändert"  # not selected: unchanged


def test_documents_by_period(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        for d in s.scalars(select(Document)):
            s.delete(d)
        s.commit()
    plan = _restore(
        engine,
        name,
        parts=["documents"],
        select=Selection(documents=[]),
        date_from=date(2026, 11, 4),
        date_to=date(2026, 11, 5),
    )
    assert plan.parts["documents"].added == 2
    with data() as s:
        assert sorted(s.scalars(select(Document.invoice_number))) == ["RE-2", "RE-3"]


def test_full_archive_restore_removes_newer_and_warns(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.add(_doc("RE-4", "Neu", 6))
        s.commit()
    plan = _restore(engine, name, parts=["documents"], dry_run=True)
    assert (plan.parts["documents"].removed, plan.parts["documents"].unchanged) == (1, 3)
    assert any("neuere Archiv-Einträge werden entfernt" in w for w in plan.warnings)


def test_reused_id_brings_backup_record_back_under_a_new_id(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.delete(s.get(Document, 3))
        s.commit()
        s.add(_doc("RE-NEU", "Andere", 7))  # SQLite reuses id 3
        s.commit()
    _restore(engine, name, parts=["documents"], select=Selection(documents=[3]))
    with data() as s:
        numbers = {d.invoice_number: d.id for d in s.scalars(select(Document))}
        assert "RE-NEU" in numbers and "RE-3" in numbers and numbers["RE-3"] != numbers["RE-NEU"]


def test_users_keep_todays_password_and_restore_deleted(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        anna = s.scalar(select(User).where(User.username == "anna"))
        s.delete(anna)
        chef = s.scalar(select(User).where(User.username == "chef"))
        chef.password_hash = "neu"
        chef.active = False
        s.add(User(username="admin2", password_hash="x", role="admin"))
        s.commit()
    _restore(engine, name, parts=["users"], select=Selection(users=["anna", "CHEF"]))
    with data() as s:
        users = {u.username: u for u in s.scalars(select(User))}
        assert set(users) == {"chef", "anna", "admin2"}
        assert users["chef"].active and users["chef"].password_hash == "neu"  # password kept
        assert users["anna"].password_hash.startswith("$argon2")


def test_conflicts_abort_and_change_nothing(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:  # backup has no admin among the selected => full user restore without admin is refused
        s.add(User(username="neuadmin", password_hash="x", role="admin"))
        s.scalar(select(User).where(User.username == "chef")).role = "user"
        s.commit()
    with data() as s:
        put_setting(s, "companies", {"items": [_company("andere", "Andere GmbH", "DE111")]}, "t")
        s.commit()
    with pytest.raises(BackupError, match="USt-IdNr. DE111"):
        _restore(engine, name, parts=["companies"], select=Selection(companies=["alloys"]))
    with pytest.raises(BackupError, match="mindestens einen Eintrag"):
        _restore(engine, name, parts=["users"], select=Selection(users=[]))
    with pytest.raises(BackupError, match="mindestens einen Teil"):
        _restore(engine, name, parts=[])
    with data() as s:
        assert [c["id"] for c in s.get(Setting, "companies").value["items"]] == ["andere"]


def test_restore_that_leaves_no_admin_is_rolled_back(engine: Engine, data: sessionmaker, folder: Path) -> None:
    with data() as s:
        s.scalar(select(User).where(User.username == "chef")).active = False  # backup: no active admin
        s.commit()
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.add(User(username="admin2", password_hash="x", role="admin"))
        s.commit()
    with pytest.raises(BackupError, match="keinen aktiven Administrator"):
        _restore(engine, name, parts=["users"])
    with data() as s:
        assert s.scalar(select(User).where(User.username == "admin2")) is not None


def test_company_comes_back_with_its_field_links(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        put_setting(s, "companies", {"items": [_company("semis", "Semis", "DE222")]}, "t")
        for f in s.scalars(select(FieldLink)):
            s.delete(f)
        s.commit()
    plan = _restore(engine, name, parts=["companies"], select=Selection(companies=["alloys"]))
    assert plan.parts["companies"].added == 1
    with data() as s:
        assert [c["id"] for c in s.get(Setting, "companies").value["items"]] == ["semis", "alloys"]
        assert [(f.company_id, f.field) for f in s.scalars(select(FieldLink))] == [("alloys", "number")]


def test_customers_settings_review(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.delete(s.scalar(select(Customer).where(Customer.lookup_key == "erp:100")))
        s.get(Setting, "idoc").value = {"enabled": False, "profile": "ehf", "interval_seconds": 60}
        s.delete(s.scalar(select(ReviewItem)))
        s.commit()
    plan = _restore(engine, name, parts=["customers", "settings", "review"], select=Selection(customers=["erp:100"]))
    assert (plan.parts["customers"].added, plan.parts["settings"].replaced, plan.parts["review"].added) == (1, 1, 1)
    with data() as s:
        assert s.scalar(select(Customer).where(Customer.lookup_key == "erp:100")).party["erp_id"] == "100"
        assert s.get(Setting, "idoc").value["profile"] == "zugferd"
        assert s.scalar(select(ReviewItem)).pdf == b"%PDF scan"


def test_full_restore_and_audit_log_untouched(engine: Engine, data: sessionmaker, folder: Path) -> None:
    name = backups.create("manual", engine=engine)
    with data() as s:
        s.add(AuditEntry(username="chef", action="danach"))
        s.add(Customer(lookup_key="name:neu", name="Neu", party={}))
        s.commit()
    plan = _restore(engine, name, parts=list(backups.PARTS))
    assert plan.parts["customers"].removed == 1
    with data() as s:
        assert s.scalar(select(func.count()).select_from(AuditEntry)) == 2  # the log is never restored


def test_prune_keeps_manual_backups(engine: Engine, data: sessionmaker, folder: Path) -> None:
    autos = [backups.create("auto", engine=engine) for _ in range(3)]
    manual = backups.create("manual", engine=engine)
    removed = backups.prune(1)
    assert sorted(removed) == sorted(autos[:2])
    assert {b.filename for b in backups.list_backups()} == {autos[2], manual}


def test_schedule_runs_once_per_day_after_the_time(engine: Engine, data: sessionmaker, folder: Path) -> None:
    with data() as s:
        put_setting(s, backups.CONFIG_KEY, {"enabled": True, "time": "02:30", "keep": 5}, "t")
        s.commit()
        early = datetime(2026, 12, 3, 1, 0, tzinfo=UTC)  # 02:00 in Berlin
        assert backups.run_scheduled(s, early) is None
        late = datetime(2026, 12, 3, 2, 0, tzinfo=UTC)  # 03:00 in Berlin
        assert backups.run_scheduled(s, late)
        assert backups.run_scheduled(s, late) is None  # already done today
        assert s.get(Setting, backups.STATUS_KEY).value["last"]["ok"] is True


def test_upload_checks_the_file(folder: Path, engine: Engine, data: sessionmaker) -> None:
    with pytest.raises(BackupError, match="ZIP"):
        backups.store_upload(b"kein zip")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app": "anderes"}))
    with pytest.raises(BackupError, match="Keine Sicherung"):
        backups.store_upload(buf.getvalue())
    original = folder / backups.create("manual", engine=engine)
    name = backups.store_upload(original.read_bytes())
    assert name.endswith("_upload.zip") and backups.inspect(name).documents


def test_file_names_are_checked(folder: Path) -> None:
    for bad in ("../etc/passwd", "erechnung_x.zip", "erechnung_2026-01-01_00-00-00_auto.zip/../x"):
        with pytest.raises(BackupError):
            backups.resolve(bad)


# --- API ----------------------------------------------------------------------


def test_api_is_admin_only(client: TestClient, folder: Path) -> None:
    assert client.get("/api/backups").status_code == 403
    assert client.post("/api/backups", json={}).status_code == 403


def test_api_create_list_preview_restore_delete(admin_client: TestClient, folder: Path) -> None:
    r = admin_client.post("/api/backups", json={"note": "vor Test"})
    assert r.status_code == 200, r.text
    name = r.json()["filename"]
    listing = admin_client.get("/api/backups").json()
    assert listing["backups"][0]["filename"] == name and "vor Test" in listing["backups"][0]["note"]
    assert listing["config"]["time"]

    contents = admin_client.get(f"/api/backups/{name}/contents").json()
    assert contents["users"]

    body = {"parts": ["settings"], "dry_run": True}
    preview = admin_client.post(f"/api/backups/{name}/restore", json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    r = admin_client.post(f"/api/backups/{name}/restore", json={**body, "dry_run": False})
    assert r.status_code == 200, r.text
    assert r.json()["pre_backup"]

    assert admin_client.get(f"/api/backups/{name}/download").content[:2] == b"PK"
    assert (
        admin_client.put("/api/backups/config", json={"enabled": True, "time": "03:15", "keep": 7}).status_code == 200
    )
    assert (
        admin_client.put("/api/backups/config", json={"enabled": True, "time": "25:00", "keep": 7}).status_code == 422
    )
    assert admin_client.delete(f"/api/backups/{name}").status_code == 200
    assert admin_client.get(f"/api/backups/{name}/contents").status_code == 404
    actions = [e["action"] for e in admin_client.get("/api/admin/audit").json()][:6]
    assert "backup.restore" in actions and "backup.delete" in actions


def test_every_table_is_backed_up() -> None:
    """A new table must be added to backups.TABLES (and a restore part) or excluded here on purpose."""
    from app.db import Base

    excluded = {"sessions"}  # logins are not worth restoring
    assert set(Base.metadata.tables) - excluded == set(backups.TABLE_BY_NAME)
