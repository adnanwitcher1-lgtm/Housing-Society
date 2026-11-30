import io
import logging
from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone

from .models import JobRun

log = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=30)

JOBS = {
    "crm_reminders": {"command": "crm_reminders", "when": "every 10 minutes",
                      "label": "CRM follow-up and site visit reminders"},
    "notifications": {"command": "send_notifications", "when": "every 10 minutes",
                      "label": "Installment reminders and pending messages"},
    "lead_scoring": {"command": "score_leads", "when": "daily", "label": "Re-score open leads (Hot / Warm / Cold)"},
    "maintenance_bills": {"command": "generate_maintenance_bills", "when": "daily", "label": "Monthly maintenance bills"},
    "document_expiry": {"command": "check_document_expiry", "when": "daily", "label": "Society document expiry alerts"},
    "ledger_catchup": {"command": "post_missing_entries", "when": "daily", "label": "Post missed entries to the ledger"},
    "backup": {"command": "backup_system", "when": "nightly", "label": "Database and files backup"},
}
GROUPS = {
    "frequent": ["crm_reminders", "notifications"],
    "daily": ["lead_scoring", "maintenance_bills", "document_expiry", "ledger_catchup"],
    "nightly": ["backup"],
}
GROUPS["all"] = GROUPS["frequent"] + GROUPS["daily"] + GROUPS["nightly"]


def run_job(name, now=None):
    """Run one job and record the outcome. Never raises: a failing job is recorded as failed."""
    spec = JOBS[name]
    now = now or timezone.now()
    JobRun.objects.filter(job=name, status=JobRun.Status.RUNNING, started_at__lte=now - STALE_AFTER).update(
        status=JobRun.Status.FAILED, finished_at=now, message="Interrupted: this run never finished.")
    if JobRun.objects.filter(job=name, status=JobRun.Status.RUNNING).exists():
        return JobRun.objects.create(job=name, status=JobRun.Status.SKIPPED, started_at=now, finished_at=now,
                                     message="The previous run is still going.")
    run = JobRun.objects.create(job=name, status=JobRun.Status.RUNNING, started_at=now)
    out = io.StringIO()
    try:
        call_command(spec["command"], stdout=out, stderr=out)
        run.status = JobRun.Status.OK
    except Exception as exc:
        log.exception("Scheduled job %s failed", name)
        run.status = JobRun.Status.FAILED
        out.write(f"\nFAILED: {exc}")
    run.finished_at = timezone.now()
    run.message = out.getvalue().strip()[-2000:]
    run.save(update_fields=["status", "finished_at", "message"])
    return run