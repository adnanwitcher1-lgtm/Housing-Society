"""Backup, verification and restore of the database and the uploaded files (SQLite)."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import django
from django.conf import settings
from django.utils import timezone

PREFIX = "estatepulse-backup-"
SAFETY_PREFIX = "estatepulse-prerestore-"
DB_IN_ZIP = "db.sqlite3"
MANIFEST = "manifest.json"
CHUNK = 1024 * 1024


class BackupError(Exception):
    """Something is wrong with a backup or its source. The message is meant to be shown to the person."""


def backup_dir():
    path = Path(getattr(settings, "BACKUP_DIR", settings.BASE_DIR / "backups"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_db_path():
    database = settings.DATABASES["default"]
    if database["ENGINE"] != "django.db.backends.sqlite3":
        raise BackupError("This backup supports SQLite only. PostgreSQL is backed up with pg_dump (deployment phase).")
    name = str(database["NAME"])
    if name == ":memory:" or name.startswith("file:") or not os.path.isfile(name):
        raise BackupError("The database file was not found.")
    return Path(name)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _zip_sha256(archive, name):
    digest = hashlib.sha256()
    with archive.open(name) as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot(db_path, destination):
    """A consistent copy of a live SQLite database, using SQLite's own online backup."""
    source = sqlite3.connect(str(db_path))
    try:
        target = sqlite3.connect(str(destination))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _integrity_ok(path):
    connection = sqlite3.connect(str(path))
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
        return bool(row) and row[0] == "ok"
    except sqlite3.DatabaseError:               # not a database at all, or too damaged to be checked
        return False
    finally:
        connection.close()


def create_backup(*, db_path=None, media_dir=None, target_dir=None, prefix=PREFIX, keep=None, now=None):
    """Write a verified backup zip and return its path. Nothing is saved if the backup does not verify."""
    db_path = Path(db_path) if db_path else resolve_db_path()
    media_dir = Path(media_dir if media_dir is not None else settings.MEDIA_ROOT)
    target_dir = Path(target_dir) if target_dir else backup_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    now = now or timezone.now()
    stamp = timezone.localtime(now).strftime("%Y%m%d-%H%M%S")
    final, number = target_dir / f"{prefix}{stamp}.zip", 1
    while final.exists():
        final = target_dir / f"{prefix}{stamp}-{number}.zip"
        number += 1
    partial = final.with_name(final.name + ".part")

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / DB_IN_ZIP
        _snapshot(db_path, snapshot)
        if not _integrity_ok(snapshot):
            raise BackupError("The database failed its integrity check, so nothing was saved.")
        files = {DB_IN_ZIP: _sha256(snapshot)}
        media_files = []
        if media_dir.is_dir():
            for path in sorted(media_dir.rglob("*")):
                if path.is_file():
                    name = "media/" + path.relative_to(media_dir).as_posix()
                    files[name] = _sha256(path)
                    media_files.append((name, path))
        manifest = {"app": "EstatePulse", "created_at": timezone.localtime(now).isoformat(), "engine": "sqlite",
                    "django": django.get_version(), "media_files": len(media_files), "files": files}
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(snapshot, DB_IN_ZIP)
            for name, path in media_files:
                archive.write(path, name)
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
    try:
        verify_archive(partial)
    except BackupError as error:
        partial.unlink(missing_ok=True)
        raise BackupError(f"The new backup did not verify ({error}). Nothing was saved; try again.")
    os.replace(partial, final)
    if keep:
        prune(target_dir, keep, prefix)
    return final


def verify_archive(path):
    """Check an archive end to end. Returns its manifest, or raises BackupError saying what is wrong."""
    path = Path(path)
    if not path.is_file():
        raise BackupError("The backup file was not found.")
    try:
        with zipfile.ZipFile(path) as archive:
            damaged = archive.testzip()
            if damaged:
                raise BackupError(f"The archive is damaged ({damaged}).")
            try:
                manifest = json.loads(archive.read(MANIFEST))
            except KeyError:
                raise BackupError("This is not an EstatePulse backup (it has no manifest).")
            expected = manifest.get("files") or {}
            if manifest.get("app") != "EstatePulse" or DB_IN_ZIP not in expected:
                raise BackupError("This is not an EstatePulse backup.")
            if set(archive.namelist()) - {MANIFEST} != set(expected):
                raise BackupError("The files in the archive do not match its manifest.")
            for name, digest in expected.items():
                if _zip_sha256(archive, name) != digest:
                    raise BackupError(f"{name} does not match its checksum.")
            with tempfile.TemporaryDirectory() as tmp:
                database = Path(tmp) / DB_IN_ZIP
                with archive.open(DB_IN_ZIP) as source, open(database, "wb") as target:
                    shutil.copyfileobj(source, target)
                if not _integrity_ok(database):
                    raise BackupError("The database inside the backup is damaged.")
    except zipfile.BadZipFile:
        raise BackupError("This file is not a valid backup archive.")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise BackupError("The backup manifest cannot be read.")
    return manifest


def restore_archive(archive_path, *, db_path, media_dir):
    """Replace the database and the uploaded files with the ones in the archive. Verifies first and stages
    everything before the first change, so a failure leaves the current data untouched."""
    manifest = verify_archive(archive_path)
    db_path, media_dir = Path(db_path), Path(media_dir)
    with tempfile.TemporaryDirectory(dir=db_path.parent) as tmp:
        tmp = Path(tmp)
        staged_db, staged_media = tmp / "db.restoring", tmp / "media"
        staged_media.mkdir()
        root = staged_media.resolve()
        with zipfile.ZipFile(archive_path) as archive:
            with archive.open(DB_IN_ZIP) as source, open(staged_db, "wb") as target:
                shutil.copyfileobj(source, target)
            for name in manifest["files"]:
                if not name.startswith("media/"):
                    continue
                target_path = (staged_media / name[len("media/"):]).resolve()
                if root not in target_path.parents:
                    raise BackupError(f"Unsafe path in the backup: {name}")
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, open(target_path, "wb") as target:
                    shutil.copyfileobj(source, target)
        try:
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
            os.replace(staged_db, db_path)
        except OSError:
            raise BackupError("The database file could not be replaced. Stop the web server and any other program "
                              "using it, then try again.")
        if media_dir.exists():
            shutil.rmtree(media_dir)
        media_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staged_media), str(media_dir))
    return manifest


def read_manifest(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read(MANIFEST))


def list_backups(target_dir=None, prefix=PREFIX):
    target_dir = Path(target_dir) if target_dir else backup_dir()
    items = []
    for path in target_dir.glob(f"{prefix}*.zip"):
        stat = path.stat()
        items.append({"name": path.name, "size": stat.st_size, "created": stat.st_mtime_ns,
                      "when": timezone.make_aware(timezone.datetime.fromtimestamp(stat.st_mtime)) if False else
                      timezone.datetime.fromtimestamp(stat.st_mtime, tz=timezone.get_current_timezone())})
    return sorted(items, key=lambda item: (item["created"], item["name"]), reverse=True)


def prune(target_dir, keep, prefix=PREFIX):
    """Delete all but the newest `keep` backups with this prefix. Returns the names removed."""
    removed = []
    for item in list_backups(target_dir, prefix)[keep:]:
        (Path(target_dir) / item["name"]).unlink(missing_ok=True)
        removed.append(item["name"])
    return removed