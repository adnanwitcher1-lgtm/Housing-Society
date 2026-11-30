from django import template

register = template.Library()


@register.filter
def can(user, module):
    """Usage: {% if user|can:"plots_manage" %} ... {% endif %}"""
    return user.is_authenticated and user.has_module(module)
