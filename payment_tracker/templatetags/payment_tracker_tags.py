from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def get_item(mapping, key):
    return mapping.get(key)


@register.filter
def inr(value):
    """``10346946.17`` -> ``1,03,46,946.17`` — Indian digit grouping, two decimals.

    Blank for a missing amount, so an unknown figure never renders as 0.00.
    """
    if value in (None, ""):
        return ""
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return value
    sign = "-" if amount < 0 else ""
    whole, _, paise = f"{abs(amount):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{sign}{whole}.{paise}"


@register.filter
def rate(value):
    """An FX rate to six decimal places, trailing zeros dropped (23.560222, 108.4)."""
    if value in (None, ""):
        return ""
    try:
        text = f"{Decimal(str(value)):.6f}"
    except (InvalidOperation, ValueError):
        return value
    return text.rstrip("0").rstrip(".")
