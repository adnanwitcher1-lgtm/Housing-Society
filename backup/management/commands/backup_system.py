from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.template.defaultfilters import filesizeformat

from audit import services as audit
from backup import services


class Command(BaseCommand):
    help = "Create a verified backup (database + uploaded files) in the backups folder and remove the old ones."

    def add_arguments(self, parser):
        parser.add_argument("--keep", type=int, help="How many backups to keep (default: BACKUP_KEEP).")

    def handle(self, *args, **options):
        keep = options["keep"] or getattr(settings, "BACKUP_KEEP", 14)
        try:
            path = services.create_backup(keep=keep)
        except services.BackupError as error:
            raise CommandError(str(error))
        files = services.read_manifest(path)["media_files"]
        text = f"{path.name} ({filesizeformat(path.stat().st_size)}, {files} uploaded file(s))"
        audit.record("backup", details=text)
        self.stdout.write(f"Backup created: {path}\n{text}")