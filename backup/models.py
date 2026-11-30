from django.db import models


class JobRun(models.Model):
    """One run of a scheduled job (reminders, scoring, billing, backup, ...)."""

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        OK = "ok", "OK"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    job = models.CharField(max_length=40, db_index=True)
    status = models.CharField(max_length=8, choices=Status.choices)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    message = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]

    def __str__(self):
        return f"{self.job} {self.status} {self.started_at:%Y-%m-%d %H:%M}"