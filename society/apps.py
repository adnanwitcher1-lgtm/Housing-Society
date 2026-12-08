from django.apps import AppConfig


class SocietyConfig(AppConfig):
    name = 'society'

    def ready(self):
        from .scope import install_form_scoping

        install_form_scoping()
