from . import services


class AuditMiddleware:
    """Remembers the current request so that model signals know who is acting and from where."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = services.set_request(request)
        try:
            return self.get_response(request)
        finally:
            services.reset_request(token)