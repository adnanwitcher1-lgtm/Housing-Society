from django import template

register = template.Library()


@register.filter
def money(value):
    """337500 -> 'PKR 337,500'."""
    try:
        return f"PKR {int(value):,}"
    except (TypeError, ValueError):
        return value


@register.filter
def pkr(value):
    """12500000 -> 'PKR 1.25 Cr', 4500000 -> 'PKR 45.00 Lac'."""
    try:
        amount = int(value)
    except (TypeError, ValueError):
        return value
    if amount >= 10_000_000:
        return f"PKR {amount / 10_000_000:.2f} Cr"
    if amount >= 100_000:
        return f"PKR {amount / 100_000:.2f} Lac"
    return f"PKR {amount:,}"
