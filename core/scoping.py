"""
Organisation isolation in one place.

Every view gets its records through these functions. The organisation always
comes from the logged-in user (resolved from the token), never from the URL or
the request body. A record in another organisation is simply not in the
queryset, so the caller gets a 404 and cannot tell whether it exists.
"""

from .models import Alert, Change, Comparison, DocumentVersion, Project


def projects_for(user):
    return Project.objects.filter(organisation_id=user.organisation_id)


def versions_for(user):
    return DocumentVersion.objects.filter(project__organisation_id=user.organisation_id)


def comparisons_for(user):
    return Comparison.objects.filter(project__organisation_id=user.organisation_id)


def changes_for(user):
    return Change.objects.filter(comparison__project__organisation_id=user.organisation_id)


def alerts_for(user):
    return Alert.objects.filter(organisation_id=user.organisation_id)
