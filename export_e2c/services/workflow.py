"""
export_e2c/services/workflow.py

Small read-side helpers:

* ``owner_labels_for`` — which owners (OwnerTeam) a user belongs to, for
  "My pending items". Returns an empty set when no team lists the user's groups.
* ``apply_rule_texts`` — rewrite status / reason / owner on the lines of every
  stored session after the rules are edited, so a settings change shows
  immediately. Only the words change; each line keeps the step it was
  computed with.
"""
from __future__ import annotations

from ..models import E2EOrder, E2EStatusRule, OwnerTeam


def owner_labels_for(user):
    if not getattr(user, "is_authenticated", False):
        return set()
    group_ids = list(user.groups.values_list("pk", flat=True))
    if not group_ids:
        return set()
    return set(OwnerTeam.objects.filter(groups__pk__in=group_ids).values_list("name", flat=True).distinct())


def apply_rule_texts(username):
    """Push the current rule texts onto every stored line; returns rows changed."""
    changed = 0
    for rule in E2EStatusRule.objects.all():
        changed += (E2EOrder.all_objects.filter(step=rule.step)
                    .exclude(status=rule.status, reason=rule.reason, owner=rule.owner)
                    .update(status=rule.status, reason=rule.reason, owner=rule.owner, updated_by=username))
    return changed
