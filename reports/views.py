import io
from datetime import date

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from accounts.permissions import module_required
from audit import services as audit

from .builders import REPORTS


def _parse(value, default):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return default


def _range(request):
    today = timezone.localdate()
    d_from = _parse(request.GET.get("from"), today.replace(day=1))
    d_to = _parse(request.GET.get("to"), today)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    return d_from, d_to


def _load(request, key):
    cfg = REPORTS.get(key)
    if not cfg:
        raise Http404
    if not request.user.has_module(cfg["perm"]):
        raise PermissionDenied
    d_from, d_to = _range(request)
    return cfg, d_from, d_to, cfg["build"](d_from, d_to)


def _subtitle(cfg, d_from, d_to):
    if cfg["dates"]:
        return f"Period: {d_from:%d %b %Y} to {d_to:%d %b %Y}"
    return f"As of {timezone.localdate():%d %b %Y}"


@module_required("dashboard")
def index(request):
    allowed = [(key, cfg) for key, cfg in REPORTS.items() if request.user.has_module(cfg["perm"])]
    return render(request, "reports/index.html", {"reports": allowed})


@module_required("dashboard")
def report(request, key):
    cfg, d_from, d_to, data = _load(request, key)
    money = set(data["money"])

    def fmt(row):
        return [f"{c:,}" if i in money and isinstance(c, int) else c for i, c in enumerate(row)]

    return render(request, "reports/report.html", {
        "key": key, "today": timezone.localdate(),
        "title": data["title"], "subtitle": _subtitle(cfg, d_from, d_to),
        "uses_dates": cfg["dates"], "d_from": d_from, "d_to": d_to,
        "headers": data["headers"], "rows": [fmt(r) for r in data["rows"]],
        "footer": fmt(data["footer"]) if data["rows"] else None,
    })


@module_required("dashboard")
def export(request, key):
    cfg, d_from, d_to, data = _load(request, key)
    wb = Workbook()
    ws = wb.active
    ws.title = data["title"][:31]
    bold = Font(bold=True)
    ws["A1"] = data["title"]
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = _subtitle(cfg, d_from, d_to)
    ws.append([])
    ws.append(data["headers"])
    for cell in ws[4]:
        cell.font = bold
    for row in data["rows"]:
        ws.append(row)
    if data["rows"]:
        ws.append(data["footer"])
        for cell in ws[ws.max_row]:
            cell.font = bold
    for i, header in enumerate(data["headers"], start=1):
        longest = max([len(str(header))] + [len(str(r[i - 1])) for r in data["rows"]])
        ws.column_dimensions[get_column_letter(i)].width = min(longest + 3, 40)
    buffer = io.BytesIO()
    wb.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{key}-{timezone.localdate():%Y%m%d}.xlsx"'
    audit.record("export", details=f"{data['title']}: {d_from} to {d_to}, {len(data['rows'])} rows")
    return response