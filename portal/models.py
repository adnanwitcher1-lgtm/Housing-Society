from django.db import models
from society.models import SocietyOwned


class Announcement(SocietyOwned):
    """Society notices shown on the resident portal. Manage them from /admin/ for now."""

    society = models.ForeignKey("society.Society", on_delete=models.CASCADE, related_name="announcements")
    title = models.CharField(max_length=150)
    body = models.TextField()
    highlight = models.BooleanField(default=False, help_text="Show with a yellow highlight")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title
