from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from backup.jobs import GROUPS, JOBS, run_job
from backup.models import JobRun


class Command(BaseCommand):
    help = "Run scheduled jobs: a group (frequent, daily, nightly, all) or job names. See the System page."

    def add_arguments(self, parser):
        parser.add_argument("targets", nargs="+")

    def handle(self, *args, **options):
        names = []
        for target in options["targets"]:
            if target in GROUPS:
                names.extend(GROUPS[target])
            elif target in JOBS:
                names.append(target)
            else:
                raise CommandError(f"Unknown job or group '{target}'. Groups: {', '.join(GROUPS)}. "
                                   f"Jobs: {', '.join(JOBS)}.")
        JobRun.objects.filter(started_at__lt=timezone.now() - timedelta(days=90)).delete()
        failed = []
        for name in dict.fromkeys(names):
            run = run_job(name)
            self.stdout.write(f"{name}: {run.get_status_display()}")
            if run.status == JobRun.Status.FAILED:
                failed.append(name)
        if failed:
            raise CommandError(f"{len(failed)} job(s) failed: {', '.join(failed)}")