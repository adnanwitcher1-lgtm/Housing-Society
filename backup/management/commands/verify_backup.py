from django.core.management.base import BaseCommand, CommandError

from backup import services


class Command(BaseCommand):
    help = "Check a backup file: archive, checksums and database integrity. Changes nothing."

    def add_arguments(self, parser):
        parser.add_argument("archive")

    def handle(self, *args, **options):
        try:
            manifest = services.verify_archive(options["archive"])
        except services.BackupError as error:
            raise CommandError(str(error))
        self.stdout.write(f"Backup is valid. Made on {manifest['created_at']}, "
                          f"{manifest['media_files']} uploaded file(s), Django {manifest['django']}.")