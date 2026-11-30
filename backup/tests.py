import hashlib
import io
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from audit.models import AuditEvent
from backup import jobs, services
from backup.models import JobRun
from backup.services import BackupError

User = get_user_model()
MEDIA = {"cnic/a.pdf": b"%PDF-a", "customers/p.png": b"PNG-p"}
BASE = datetime(2026, 3, 5, 2, 0, 0, tzinfo=dt_timezone.utc)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_db(path, names=("ali", "sana", "bilal")):
    connection = sqlite3.connect(str(path))
    connection.execute("create table people (id integer primary key, name text)")
    connection.executemany("insert into people (name) values (?)", [(n,) for n in names])
    connection.commit()
    connection.close()


def names(path):
    connection = sqlite3.connect(str(path))
    try:
        return [row[0] for row in connection.execute("select name from people order by id")]
    finally:
        connection.close()


def write_media(folder, files):
    for name, content in files.items():
        target = Path(folder) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def tree(folder):
    folder = Path(folder)
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def write_zip(path, files, manifest_files=None, app="EstatePulse"):
    manifest = {"app": app, "created_at": "2026-03-05T02:00:00", "engine": "sqlite", "django": "x",
                "media_files": 0, "files": manifest_files if manifest_files is not None else {n: sha(c) for n, c in files.items()}}
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        archive.writestr("manifest.json", __import__("json").dumps(manifest))


class Base(TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.db, self.media, self.backups = self.root / "db.sqlite3", self.root / "media", self.root / "backups"
        make_db(self.db)
        write_media(self.media, MEDIA)

    def backup(self, now=BASE, **kw):
        return services.create_backup(db_path=self.db, media_dir=self.media, target_dir=self.backups, now=now, **kw)

    def use_folders(self):
        for override in (override_settings(MEDIA_ROOT=str(self.media), BACKUP_DIR=str(self.backups), BACKUP_KEEP=2),
                         mock.patch("backup.services.resolve_db_path", return_value=self.db)):
            override.__enter__()
            self.addCleanup(override.__exit__, None, None, None)


class BackupServiceTests(Base):
    def test_backup_contains_the_database_files_and_a_manifest(self):
        path = self.backup()
        self.assertRegex(path.name, r"^estatepulse-backup-\d{8}-\d{6}\.zip$")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()),
                             {"db.sqlite3", "media/cnic/a.pdf", "media/customers/p.png", "manifest.json"})
            manifest = __import__("json").loads(archive.read("manifest.json"))
            self.assertEqual((manifest["app"], manifest["engine"], manifest["media_files"]), ("EstatePulse", "sqlite", 2))
            self.assertEqual(manifest["files"]["media/cnic/a.pdf"], sha(MEDIA["cnic/a.pdf"]))
            self.assertEqual(manifest["files"]["db.sqlite3"], sha(archive.read("db.sqlite3")))
            snapshot = self.root / "snap.sqlite3"
            snapshot.write_bytes(archive.read("db.sqlite3"))
        self.assertEqual(names(snapshot), ["ali", "sana", "bilal"])
        self.assertEqual(services.verify_archive(path)["media_files"], 2)

    def test_verify_finds_every_kind_of_damage(self):
        db_bytes = self.db.read_bytes()
        good = self.root / "good.zip"
        write_zip(good, {"db.sqlite3": db_bytes, "media/a.txt": b"hello"})
        self.assertEqual(services.verify_archive(good)["app"], "EstatePulse")
        cases = [
            ("a checksum", {"db.sqlite3": db_bytes, "media/a.txt": b"hello"},
             {"db.sqlite3": sha(db_bytes), "media/a.txt": sha(b"other")}, "does not match its checksum"),
            ("an extra file", {"db.sqlite3": db_bytes, "media/a.txt": b"hello", "media/evil.txt": b"x"},
             {"db.sqlite3": sha(db_bytes), "media/a.txt": sha(b"hello")}, "do not match its manifest"),
            ("a broken database", {"db.sqlite3": b"not a database at all" * 10}, None, "database inside the backup is damaged"),
        ]
        for label, files, manifest_files, message in cases:
            bad = self.root / f"{label}.zip"
            write_zip(bad, files, manifest_files)
            with self.assertRaisesMessage(BackupError, message):
                services.verify_archive(bad)
        foreign = self.root / "foreign.zip"
        write_zip(foreign, {"db.sqlite3": db_bytes}, app="SomethingElse")
        with self.assertRaisesMessage(BackupError, "not an EstatePulse backup"):
            services.verify_archive(foreign)
        no_manifest = self.root / "plain.zip"
        with zipfile.ZipFile(no_manifest, "w") as archive:
            archive.writestr("db.sqlite3", db_bytes)
        with self.assertRaisesMessage(BackupError, "no manifest"):
            services.verify_archive(no_manifest)
        text = self.root / "text.zip"
        text.write_text("hello")
        with self.assertRaisesMessage(BackupError, "not a valid backup"):
            services.verify_archive(text)
        with self.assertRaisesMessage(BackupError, "not found"):
            services.verify_archive(self.root / "missing.zip")

    def test_restore_brings_back_the_database_and_the_files(self):
        path = self.backup()
        connection = sqlite3.connect(str(self.db))
        connection.execute("delete from people where name = 'ali'")
        connection.execute("insert into people (name) values ('intruder')")
        connection.commit()
        connection.close()
        write_media(self.media, {"cnic/a.pdf": b"changed", "junk.txt": b"junk"})
        (self.media / "customers" / "p.png").unlink()
        services.restore_archive(path, db_path=self.db, media_dir=self.media)
        self.assertEqual(names(self.db), ["ali", "sana", "bilal"])
        self.assertEqual(tree(self.media), MEDIA)
        self.assertEqual(list(self.root.glob("*restoring*")), [])

    def test_a_bad_archive_changes_nothing(self):
        path = self.backup()
        tampered = self.root / "tampered.zip"
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(tampered, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                target.writestr(name, b"CHANGED" if name == "media/cnic/a.pdf" else data)
        connection = sqlite3.connect(str(self.db))
        connection.execute("insert into people (name) values ('kept')")
        connection.commit()
        connection.close()
        write_media(self.media, {"new.txt": b"new"})
        with self.assertRaises(BackupError):
            services.restore_archive(tampered, db_path=self.db, media_dir=self.media)
        self.assertEqual(names(self.db)[-1], "kept")
        self.assertIn("new.txt", tree(self.media))

    def test_restore_refuses_paths_that_escape_the_media_folder(self):
        evil = self.root / "evil.zip"
        write_zip(evil, {"db.sqlite3": self.db.read_bytes(), "media/../evil.txt": b"gotcha"})
        connection = sqlite3.connect(str(self.db))
        connection.execute("insert into people (name) values ('kept')")
        connection.commit()
        connection.close()
        with self.assertRaisesMessage(BackupError, "Unsafe path"):
            services.restore_archive(evil, db_path=self.db, media_dir=self.media)
        self.assertEqual(list(self.root.rglob("evil.txt")), [])
        self.assertEqual(names(self.db)[-1], "kept")

    def test_prune_keeps_the_newest_backups_of_the_same_kind(self):
        made = [self.backup(now=BASE + timedelta(seconds=i)) for i in range(5)]
        safety = self.backup(now=BASE + timedelta(seconds=9), prefix=services.SAFETY_PREFIX)
        removed = services.prune(self.backups, 3)
        self.assertEqual(sorted(removed), sorted(p.name for p in made[:2]))
        left = sorted(p.name for p in self.backups.glob("estatepulse-backup-*.zip"))
        self.assertEqual(left, sorted(p.name for p in made[2:]))
        self.assertTrue(safety.exists())
        again = self.backup(now=BASE + timedelta(seconds=2))                # same second as an existing one: no clash
        self.assertNotEqual(again, made[2])

    def test_which_databases_can_be_backed_up(self):
        with self.assertRaisesMessage(BackupError, "not found"):
            services.resolve_db_path()                                      # the test database lives in memory
        postgres = {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "x"}}
        with mock.patch.object(settings, "DATABASES", postgres):
            with self.assertRaisesMessage(BackupError, "SQLite only"):
                services.resolve_db_path()
        sqlite = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(self.db)}}
        with mock.patch.object(settings, "DATABASES", sqlite):
            self.assertEqual(services.resolve_db_path(), self.db)


class CommandTests(Base):
    def test_backup_command_prunes_and_is_audited(self):
        self.use_folders()
        for _ in range(3):
            out = io.StringIO()
            call_command("backup_system", stdout=out)
        self.assertIn("2 uploaded file(s)", out.getvalue())
        self.assertEqual(len(list(self.backups.glob("estatepulse-backup-*.zip"))), 2)           # BACKUP_KEEP = 2
        self.assertEqual(AuditEvent.objects.filter(action="backup").count(), 3)
        self.assertFalse(list(self.backups.glob("*.part")))

    def test_restore_command_needs_yes_and_makes_a_safety_backup(self):
        self.use_folders()
        archive = self.backup(now=BASE)
        connection = sqlite3.connect(str(self.db))
        connection.execute("insert into people (name) values ('later')")
        connection.commit()
        connection.close()
        with self.assertRaisesMessage(CommandError, "--yes"):
            call_command("restore_system", str(archive))
        self.assertEqual(names(self.db)[-1], "later")                        # nothing happened without --yes
        out = io.StringIO()
        call_command("restore_system", str(archive), "--yes", stdout=out)
        self.assertEqual(names(self.db), ["ali", "sana", "bilal"])
        safety = list(self.backups.glob("estatepulse-prerestore-*.zip"))
        self.assertEqual(len(safety), 1)
        services.verify_archive(safety[0])
        with zipfile.ZipFile(safety[0]) as zf:
            copy = self.root / "safety.sqlite3"
            copy.write_bytes(zf.read("db.sqlite3"))
        self.assertEqual(names(copy)[-1], "later")                           # the state before the restore is kept
        self.assertEqual(AuditEvent.objects.filter(action="restore").count(), 1)
        with self.assertRaises(CommandError):
            call_command("restore_system", str(self.root / "missing.zip"), "--yes")

    def test_verify_command(self):
        archive = self.backup()
        out = io.StringIO()
        call_command("verify_backup", str(archive), stdout=out)
        self.assertIn("Backup is valid", out.getvalue())
        bad = self.root / "bad.zip"
        bad.write_text("nope")
        with self.assertRaises(CommandError):
            call_command("verify_backup", str(bad))


class JobTests(TestCase):
    def test_run_job_records_success_and_failure(self):
        def good(name, *args, **kwargs):
            kwargs["stdout"].write("Scored 4 open lead(s)")

        with mock.patch("backup.jobs.call_command", side_effect=good):
            ok = jobs.run_job("lead_scoring")
        self.assertEqual((ok.status, ok.finished_at is not None), ("ok", True))
        self.assertIn("Scored 4", ok.message)
        with mock.patch("backup.jobs.call_command", side_effect=RuntimeError("boom")), \
                self.assertLogs("backup.jobs", level="ERROR"):
            failed = jobs.run_job("lead_scoring")
        self.assertEqual(failed.status, "failed")
        self.assertIn("boom", failed.message)

    def test_overlapping_runs_are_skipped_and_stale_ones_are_closed(self):
        now = timezone.now()
        JobRun.objects.create(job="notifications", status="running", started_at=now - timedelta(minutes=5))
        with mock.patch("backup.jobs.call_command") as command:
            skipped = jobs.run_job("notifications")
        command.assert_not_called()
        self.assertEqual(skipped.status, "skipped")
        JobRun.objects.all().delete()
        stuck = JobRun.objects.create(job="notifications", status="running", started_at=now - timedelta(hours=2))
        with mock.patch("backup.jobs.call_command"):
            fresh = jobs.run_job("notifications")
        stuck.refresh_from_db()
        self.assertEqual((stuck.status, fresh.status), ("failed", "ok"))
        self.assertIn("Interrupted", stuck.message)

    def test_run_scheduled_groups_failures_and_cleanup(self):
        JobRun.objects.create(job="backup", status="ok", started_at=timezone.now() - timedelta(days=100))

        def fake(name, *args, **kwargs):
            if name == "score_leads":
                raise RuntimeError("scoring broke")
            kwargs["stdout"].write("done")

        with mock.patch("backup.jobs.call_command", side_effect=fake), self.assertLogs("backup.jobs", level="ERROR"):
            with self.assertRaisesMessage(CommandError, "1 job(s) failed: lead_scoring"):
                call_command("run_scheduled", "daily", stdout=io.StringIO())
        statuses = dict(JobRun.objects.values_list("job", "status"))
        self.assertEqual(statuses, {"lead_scoring": "failed", "maintenance_bills": "ok", "document_expiry": "ok",
                                    "ledger_catchup": "ok"})                              # the 100-day-old row is gone
        with self.assertRaisesMessage(CommandError, "Unknown job"):
            call_command("run_scheduled", "weekly")
        with mock.patch("backup.jobs.call_command") as command:
            call_command("run_scheduled", "nightly", "backup", stdout=io.StringIO())
        self.assertEqual(command.call_count, 1)                                          # the same job is not run twice


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.use_folders()
        User.objects.create_user("admin1", password="pass12345", role="society_admin")
        User.objects.create_user("acc", password="pass12345", role="accountant")
        User.objects.create_user("guard1", password="pass12345", role="security_guard")

    def login(self, name):
        self.client.login(username=name, password="pass12345")

    def test_system_page_and_permissions(self):
        archive = self.backup()
        JobRun.objects.create(job="notifications", status="ok", started_at=timezone.now(), message="Queued 3 reminder(s).")
        self.login("admin1")
        page = self.client.get(reverse("backup:status"))
        self.assertContains(page, "Installment reminders and pending messages")
        self.assertContains(page, "Queued 3 reminder")
        self.assertContains(page, archive.name)
        self.assertContains(page, "Not run yet")
        for name in ("acc", "guard1"):
            self.login(name)
            self.assertEqual(self.client.get(reverse("backup:status")).status_code, 403, name)
            self.assertEqual(self.client.post(reverse("backup:backup_now")).status_code, 403, name)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("backup:status")).status_code, 302)

    def test_backup_now_button(self):
        self.login("admin1")
        r = self.client.post(reverse("backup:backup_now"))
        self.assertEqual(r.status_code, 302)
        created = list(self.backups.glob("estatepulse-backup-*.zip"))
        self.assertEqual(len(created), 1)
        services.verify_archive(created[0])
        event = AuditEvent.objects.get(action="backup")
        self.assertEqual((event.username, "System page" in event.details), ("admin1", True))
        with mock.patch("backup.services.resolve_db_path", side_effect=BackupError("The database file was not found.")):
            failed = self.client.post(reverse("backup:backup_now"), follow=True)
        self.assertContains(failed, "The database file was not found.")
        self.assertEqual(len(list(self.backups.glob("estatepulse-backup-*.zip"))), 1)