"""Works out which society the signed-in user is working in and activates it for the request."""
from . import scope

SESSION_KEY = "society_id"


def _resident_society_id(user):
    from sales.models import Customer

    return Customer._base_manager.filter(user=user).values_list("society_id", flat=True).first()


class CurrentSocietyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.society = None
        request.societies = []
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            societies = list(user.accessible_societies())
            request.societies = societies
            chosen = None
            if getattr(user, "role", "") == "resident":
                wanted = _resident_society_id(user)
                chosen = next((s for s in societies if s.pk == wanted), None)
            else:
                wanted = request.session.get(SESSION_KEY)
                chosen = next((s for s in societies if s.pk == wanted), None)
                if chosen is None and societies:
                    chosen = societies[0]
                    request.session[SESSION_KEY] = chosen.pk
            request.society = chosen
        token = scope.set_current(request.society.pk if request.society else None)
        try:
            return self.get_response(request)
        finally:
            scope.reset_current(token)
