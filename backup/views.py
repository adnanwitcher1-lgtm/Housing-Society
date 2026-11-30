from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect, render
from django.template.defaultfilters import filesizeformat
from django.views.decorators.http import require_POST

from accounts.permissions import module_required
from audit import services as audit
from crm import integrations

from . import services
from .jobs import JOBS
from .models import JobRun


@module_required("system_manage")
def status(request):
    jobs = [{"name": name, **spec, "last": JobRun.objects.filter(job=name).first()} for name, spec in JOBS.items()]
    return render(request, "backup/status.html", {
        "jobs": jobs, "backups": services.list_backups(), "safety": services.list_backups(prefix=services.SAFETY_PREFIX)[:5],
        "backup_dir": services.backup_dir(), "keep": getattr(settings, "BACKUP_KEEP", 14),
    })


@module_required("system_manage")
@require_POST
def backup_now(request):
    try:
        path = services.create_backup(keep=getattr(settings, "BACKUP_KEEP", 14))
    except services.BackupError as error:
        messages.error(request, str(error))
    else:
        audit.record("backup", details=f"{path.name} ({filesizeformat(path.stat().st_size)}), started from the System page")
        messages.success(request, f"Backup created: {path.name}")
    return redirect("backup:status")


@module_required("system_manage")
def integrations_page(request):
    results = integrations.live_checks() if request.method == "POST" else None
    return render(request, "backup/integrations.html", {
        "config": integrations.config_status(), "results": results,
        "urls": integrations.webhook_urls(), "activity": integrations.last_activity(),
    })