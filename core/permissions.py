"""
Role checks, enforced on the server for every endpoint.

Every class also requires the user to belong to an organisation, so an account
with no tenant (the Django superuser) can never read tenant data through the API.
A failed check returns 403. Asking for another organisation's record is handled
separately by queryset scoping and returns 404.
"""

from rest_framework.permissions import BasePermission

from .models import User


class HasRole(BasePermission):
    allowed_roles = ()
    message = "Your role is not allowed to do this."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.organisation_id
            and user.role in self.allowed_roles
        )


class IsOrgMember(HasRole):
    """Any role, as long as the user belongs to an organisation."""

    allowed_roles = tuple(User.Role.values)


class IsDesigner(HasRole):
    allowed_roles = (User.Role.DESIGNER,)


class IsReviewer(HasRole):
    allowed_roles = (User.Role.REVIEWER,)


class IsDesignerOrReviewer(HasRole):
    allowed_roles = (User.Role.DESIGNER, User.Role.REVIEWER)


class IsMarketing(HasRole):
    allowed_roles = (User.Role.MARKETING,)


class IsDepartmentUser(HasRole):
    """Marketing or Sales: the roles that receive alerts for their own department."""

    allowed_roles = (User.Role.MARKETING, User.Role.SALES)
