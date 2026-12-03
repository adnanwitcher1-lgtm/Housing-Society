from .models import Society


def current_society(request):
    """The society the user is working in (switchable from the top bar) and the ones they may switch to."""
    society = getattr(request, "society", None) or Society.objects.order_by("pk").first()
    return {"society": society, "switchable_societies": getattr(request, "societies", [])}
