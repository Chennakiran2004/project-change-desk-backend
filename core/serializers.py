"""
Output shapes for the API. All of these are read-only: input is validated in
the views and services, so a client can never set a status or an owner directly.
"""

from rest_framework import serializers

from .models import Alert, Change, Comparison, Decision, DocumentVersion, Organisation, Project, User


class OrganisationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organisation
        fields = ["id", "name", "slug", "brand_color", "require_reject_comment"]
        read_only_fields = fields


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "email", "role"]
        read_only_fields = fields


class ProjectSerializer(serializers.ModelSerializer):
    version_count = serializers.IntegerField(read_only=True)
    latest_version = serializers.IntegerField(read_only=True)

    class Meta:
        model = Project
        fields = ["id", "name", "created_at", "version_count", "latest_version"]
        read_only_fields = fields


class VersionSerializer(serializers.ModelSerializer):
    """A version in a list: everything except the full text."""

    uploaded_by = serializers.CharField(source="uploaded_by.username", read_only=True)

    class Meta:
        model = DocumentVersion
        fields = ["id", "version_number", "file_name", "uploaded_by", "created_at"]
        read_only_fields = fields


class VersionDetailSerializer(VersionSerializer):
    class Meta(VersionSerializer.Meta):
        fields = VersionSerializer.Meta.fields + ["content"]
        read_only_fields = fields


class DecisionSerializer(serializers.ModelSerializer):
    reviewer = serializers.CharField(source="reviewer.username", read_only=True)
    decision = serializers.CharField(source="verdict", read_only=True)

    class Meta:
        model = Decision
        fields = ["id", "decision", "comment", "reviewer", "created_at"]
        read_only_fields = fields


class ChangeSerializer(serializers.ModelSerializer):
    project = serializers.SerializerMethodField()
    comparison = serializers.IntegerField(source="comparison_id", read_only=True)
    from_version = serializers.IntegerField(source="comparison.from_version.version_number", read_only=True)
    to_version = serializers.IntegerField(source="comparison.to_version.version_number", read_only=True)
    decision = serializers.SerializerMethodField()

    class Meta:
        model = Change
        fields = [
            "id", "project", "comparison", "from_version", "to_version",
            "field", "old_value", "new_value", "evidence_old", "evidence_new",
            "department", "suggested_action", "is_inferred",
            "status", "created_at", "decision",
        ]
        read_only_fields = fields

    def get_project(self, change):
        project = change.comparison.project
        return {"id": project.id, "name": project.name}

    def get_decision(self, change):
        """The reviewer's decision, or null while the change is still pending."""
        decisions = list(change.decisions.all())
        return DecisionSerializer(decisions[-1]).data if decisions else None


class ComparisonSerializer(serializers.ModelSerializer):
    project = serializers.IntegerField(source="project_id", read_only=True)
    from_version = serializers.IntegerField(source="from_version.version_number", read_only=True)
    to_version = serializers.IntegerField(source="to_version.version_number", read_only=True)
    created_by = serializers.CharField(source="created_by.username", read_only=True)
    can_retry = serializers.SerializerMethodField()
    changes = ChangeSerializer(many=True, read_only=True)

    class Meta:
        model = Comparison
        fields = [
            "id", "project", "from_version", "to_version", "status", "error_message",
            "discarded_count", "can_retry", "created_by", "created_at", "updated_at", "changes",
        ]
        read_only_fields = fields

    def get_can_retry(self, comparison):
        return comparison.status == Comparison.Status.FAILED


class AlertSerializer(serializers.ModelSerializer):
    change = ChangeSerializer(read_only=True)

    class Meta:
        model = Alert
        fields = ["id", "department", "is_read", "created_at", "change"]
        read_only_fields = fields
