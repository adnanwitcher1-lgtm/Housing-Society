from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from audit import services as audit
from backup import services


class Command(BaseCommand):
    help = "Restore the database and uploaded files from a backup. Stop the web server first."

    def add_arguments(self, parser):
        parser.add_argument("archive")
        parser.add_argument("--yes", action="store_true", help="Confirm that the current data may be replaced.")

    def handle(self, *args, **options):
        archive = Path(options["archive"])
        try:
            manifest = services.verify_archive(archive)
        except services.BackupError as error:
            raise CommandError(str(error))
        if not options["yes"]:
            raise CommandError(
                f"This REPLACES the current database and uploaded files with the backup made on "
                f"{manifest['created_at']}. Stop the web server first, then run the same command with --yes. "
                "A safety backup of the current state is made automatically before anything changes.")
        try:
            db_path = services.resolve_db_path()
            safety = services.create_backup(prefix=services.SAFETY_PREFIX, keep=5)
            self.stdout.write(f"Safety backup of the current state: {safety}")
            if str(settings.DATABASES["default"]["NAME"]) == str(db_path):
                connections.close_all()
            services.restore_archive(archive, db_path=db_path, media_dir=settings.MEDIA_ROOT)
        except services.BackupError as error:
            raise CommandError(str(error))
        audit.record("restore", details=f"Restored {archive.name} (made {manifest['created_at']}). "
                                        f"Safety copy: {safety.name}")
        self.stdout.write("Restored. If the backup is older than the code, run: python manage.py migrate "
                          "Then start the server.")