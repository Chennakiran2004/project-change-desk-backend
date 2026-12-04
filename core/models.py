"""
Data model for Project Change Desk.

Isolation rule: every record belongs to exactly one Organisation, either
directly or through its Project. Views must always filter by the logged-in
user's organisation and never trust an organisation id sent by the client.
"""

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class Organisation(models.Model):
    """A client organisation (tenant). Onboarding a client = adding one row here."""

    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(unique=True)

    # Simple per-organisation configuration (branding and approval settings).
    brand_color = models.CharField(max_length=7, default="#1f4e79")
    require_reject_comment = models.BooleanField(
        default=True,
        help_text="If on, a reviewer must write a comment when rejecting a change.",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class User(AbstractUser):
    """A login. Each user has one organisation and one role."""

    class Role(models.TextChoices):
        DESIGNER = "designer", "Designer"
        REVIEWER = "reviewer", "Reviewer"
        MARKETING = "marketing", "Marketing"
        SALES = "sales", "Sales"

    # Null only for the Django superuser, who is not a tenant user.
    organisation = models.ForeignKey(
        Organisation, on_delete=models.CASCADE, related_name="users", null=True, blank=True
    )
    role = models.CharField(max_length=20, choices=Role.choices, blank=True)

    def __str__(self):
        return f"{self.username} ({self.role or 'no role'})"


class Project(models.Model):
    organisation = models.ForeignKey(Organisation, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "name"], name="unique_project_name_per_org"),
        ]

    def __str__(self):
        return self.name


class DocumentVersion(models.Model):
    """One uploaded brief. Rows are only ever added, never edited or replaced."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    file_name = models.CharField(max_length=255)
    content = models.TextField(help_text="Original text of the uploaded TXT or PDF.")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="uploads")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["version_number"]
        constraints = [
            models.UniqueConstraint(fields=["project", "version_number"], name="unique_version_per_project"),
        ]

    def __str__(self):
        return f"{self.project.name} v{self.version_number}"


class Comparison(models.Model):
    """One AI comparison run between two versions of the same project."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"      # created, AI not finished yet
        COMPLETE = "complete", "Complete"   # AI answered and the result was saved
        FAILED = "failed", "Failed"         # timeout or bad response; can be retried

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="comparisons")
    from_version = models.ForeignKey(DocumentVersion, on_delete=models.PROTECT, related_name="+")
    to_version = models.ForeignKey(DocumentVersion, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error_message = models.TextField(blank=True)
    # How many AI-reported changes were thrown away because their evidence
    # quote was not found in the source text.
    discarded_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="comparisons")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # One comparison per pair of versions. A failed one is retried, not duplicated,
            # so the same change can never be queued for review twice.
            models.UniqueConstraint(fields=["from_version", "to_version"], name="unique_comparison_per_version_pair"),
        ]

    def __str__(self):
        return f"{self.project.name} v{self.from_version.version_number} to v{self.to_version.version_number}"


class Change(models.Model):
    """One difference found by the AI. Starts pending; only a reviewer can decide it."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    class Department(models.TextChoices):
        MARKETING = "marketing", "Marketing"
        SALES = "sales", "Sales"
        BOTH = "both", "Marketing and Sales"

    comparison = models.ForeignKey(Comparison, on_delete=models.CASCADE, related_name="changes")
    field = models.CharField(max_length=200)
    old_value = models.TextField()
    new_value = models.TextField()
    evidence_old = models.TextField(help_text="Exact quote from the earlier version.")
    evidence_new = models.TextField(help_text="Exact quote from the later version.")
    department = models.CharField(max_length=20, choices=Department.choices)
    suggested_action = models.TextField()
    is_inferred = models.BooleanField(
        default=True,
        help_text="True when the department impact is the AI's inference, not stated in the brief.",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.field}: {self.old_value} -> {self.new_value} [{self.status}]"


class Decision(models.Model):
    """Append-only record of a reviewer's approve or reject."""

    class Verdict(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    change = models.ForeignKey(Change, on_delete=models.CASCADE, related_name="decisions")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="decisions")
    verdict = models.CharField(max_length=20, choices=Verdict.choices)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.verdict} by {self.reviewer.username}"


class Alert(models.Model):
    """In-app alert for one department, created when a change is approved."""

    class Department(models.TextChoices):
        MARKETING = "marketing", "Marketing"
        SALES = "sales", "Sales"

    organisation = models.ForeignKey(Organisation, on_delete=models.CASCADE, related_name="alerts")
    department = models.CharField(max_length=20, choices=Department.choices)
    change = models.ForeignKey(Change, on_delete=models.CASCADE, related_name="alerts")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.department} alert for change {self.change_id}"
