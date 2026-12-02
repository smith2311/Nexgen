"""Who sees the Visa Management module.

Every employee is a visa applicant by default (decorators._visa_role), so the
landing tile and the sidebar link are gated on the email domain rather than a
group. The domains are the Meril group's Zoho domains, the same list that
decides who may sign in (SOCIAL_AUTH_ZOHO_WHITELISTED_DOMAINS), so a domain
added there opens Visa Management too.
"""

from django.conf import settings


def visa_email_domains():
    return {d.strip().lower() for d in settings.SOCIAL_AUTH_ZOHO_WHITELISTED_DOMAINS}


def can_access(user):
    """True for a signed-in user whose email is on one of the group's Zoho domains."""
    if not getattr(user, "is_authenticated", False):
        return False
    email = (user.email or "").strip().lower()
    if "@" not in email:
        return False
    return email.rsplit("@", 1)[1] in visa_email_domains()
