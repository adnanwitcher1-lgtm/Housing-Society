from .models import Society


def current_society(request):
    """Single-society mode for now; multi-society support comes later."""
    return {"society": Society.objects.first()}
