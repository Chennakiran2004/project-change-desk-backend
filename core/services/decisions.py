"""
The only place a change's status can move.

Approve or reject writes three things in one database transaction: the Decision
row (history), the new status on the Change, and, on approval, one Alert per
affected department. Either all of it is saved or none of it.
"""

from django.db import transaction

from core.models import Alert, Change, Decision
from core.scoping import changes_for


class DecisionError(Exception):
    """The decision cannot be recorded. status_code says which HTTP error to return."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def departments_for(change):
    """Which departments get an alert for this change."""
    if change.department == Change.Department.BOTH:
        return [Alert.Department.MARKETING, Alert.Department.SALES]
    return [change.department]


def decide(change_id, reviewer, verdict, comment):
    """Record a reviewer's approve/reject on a pending change in their organisation."""
    if verdict not in Decision.Verdict.values:
        raise DecisionError("decision must be 'approved' or 'rejected'.")
    comment = (comment or "").strip()

    with transaction.atomic():
        # Lock the row so two reviewers cannot decide the same change at once.
        # changes_for() limits the lookup to the reviewer's own organisation.
        change = (
            changes_for(reviewer)
            .select_for_update(of=("self",))
            .select_related("comparison__project__organisation")
            .filter(pk=change_id)
            .first()
        )
        if change is None:
            raise DecisionError("Change not found.", status_code=404)
        if change.status != Change.Status.PENDING:
            raise DecisionError(
                f"This change was already {change.status} and cannot be decided again.",
                status_code=409,
            )

        organisation = change.comparison.project.organisation
        if verdict == Decision.Verdict.REJECTED and organisation.require_reject_comment and not comment:
            raise DecisionError("A comment is required when rejecting a change.")

        Decision.objects.create(change=change, reviewer=reviewer, verdict=verdict, comment=comment)
        change.status = verdict
        change.save(update_fields=["status"])

        if verdict == Decision.Verdict.APPROVED:
            Alert.objects.bulk_create([
                Alert(organisation=organisation, department=department, change=change)
                for department in departments_for(change)
            ])
    return change
