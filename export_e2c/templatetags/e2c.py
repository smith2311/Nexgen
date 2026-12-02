"""Formatting filters for Export E2E templates: ``{% load e2c %}``."""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django import template

register = template.Library()


def _dec(value):
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


@register.filter
def cell(value):
    """A grid cell: dates as 02-Apr-2025, whole numbers with separators,
    fractions to 2 dp (the old grids' {0:N2}), blanks empty."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dt.datetime):
        return value.strftime("%d-%b-%Y %H:%M")
    if isinstance(value, dt.date):
        return value.strftime("%d-%b-%Y")
    if isinstance(value, (int, float, Decimal)):
        d = Decimal(str(value))
        if d == d.to_integral_value():
            return f"{int(d):,}"
        return f"{d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}"
    return value


@register.filter
def n0(value):
    d = _dec(value)
    return "" if d is None else f"{d.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,}"


@register.filter
def e2c_admin(user):
    """``{% if request.user|e2c_admin %}`` — shows admin-only links (the views
    enforce the same rule server-side)."""
    from ..access import is_e2c_admin
    return is_e2c_admin(user)


@register.filter
def n2(value):
    d = _dec(value)
    return "" if d is None else f"{d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}"


@register.filter
def amount(value, measure):
    """A dashboard amount: units under View type "Quantity" ("qty"), else lakh to 2 dp."""
    return cell(value) if measure else n2(value)


@register.filter
def line_stage(step):
    """E2E step → its dashboard stage key (a CSS modifier)."""
    from ..services.e2e import STAGE_OF_STEP
    return STAGE_OF_STEP.get(step, "other")


@register.filter
def shipment_stage_label(stage):
    """Shipment stage key → its label ("transit" → "In transit")."""
    from ..services.e2e import SHIPMENT_STAGES
    return dict(SHIPMENT_STAGES).get(stage, stage)
