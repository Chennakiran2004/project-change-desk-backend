"""
API views for Project Change Desk.

Two rules hold for every view in this file:
  1. permission_classes decides WHO may call it (role check, 403 on failure).
  2. Records are fetched only through core.scoping, which limits them to the
     caller's organisation (404 for anything outside it).
"""

from django.contrib.auth import authenticate
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import scoping
from .models import Change, Comparison, DocumentVersion, Project, User
from .permissions import IsDepartmentUser, IsDesigner, IsDesignerOrReviewer, IsOrgMember, IsReviewer
from .serializers import (
    AlertSerializer,
    ChangeSerializer,
    ComparisonSerializer,
    DecisionSerializer,
    OrganisationSerializer,
    ProjectSerializer,
    UserSerializer,
    VersionDetailSerializer,
    VersionSerializer,
)
from .services import ai_compare
from .services.decisions import DecisionError, decide
from .services.documents import UploadError, extract_text


def error(message, code=status.HTTP_400_BAD_REQUEST):
    """Every error from this API has the same shape: {"detail": "..."}."""
    return Response({"detail": message}, status=code)


def session_payload(user):
    return {
        "user": UserSerializer(user).data,
        "role": user.role,
        "organisation": OrganisationSerializer(user.organisation).data,
    }


# Related rows the change serializer reads; loading them up front avoids a query per change.
CHANGE_RELATED = (
    "comparison__project",
    "comparison__from_version",
    "comparison__to_version",
)


def with_change_details(queryset):
    return queryset.select_related(*CHANGE_RELATED).prefetch_related("decisions__reviewer")


def with_comparison_details(queryset):
    return queryset.select_related("from_version", "to_version", "created_by", "project").prefetch_related(
        "changes__decisions__reviewer",
        "changes__comparison__project",
        "changes__comparison__from_version",
        "changes__comparison__to_version",
    )


# --- Auth ----------------------------------------------------------------------

class LoginView(APIView):
    """POST /api/auth/login  {username (or email), password} -> token, role, branding."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        identifier = request.data.get("username") or request.data.get("email") or ""
        password = request.data.get("password") or ""
        if not isinstance(identifier, str) or not isinstance(password, str) or not identifier or not password:
            return error("Enter your username and password.")

        identifier = identifier.strip()
        username = identifier
        if "@" in identifier:
            match = User.objects.filter(email__iexact=identifier).first()
            username = match.username if match else identifier

        user = authenticate(request, username=username, password=password)
        # Same message for a wrong username and a wrong password.
        if user is None:
            return error("Incorrect username or password.")
        if not user.organisation_id or not user.role:
            return error("This account is not set up for an organisation.", status.HTTP_403_FORBIDDEN)

        token, _ = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, **session_payload(user)})


class MeView(APIView):
    """GET /api/auth/me -> the same user/role/branding as login, for page reloads."""

    permission_classes = [IsOrgMember]

    def get(self, request):
        return Response(session_payload(request.user))


class LogoutView(APIView):
    """POST /api/auth/logout -> deletes the token so it stops working."""

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# --- Projects and versions -------------------------------------------------------

def projects_with_counts(user):
    return scoping.projects_for(user).annotate(
        version_count=Count("versions"),
        latest_version=Max("versions__version_number"),
    ).order_by("name")


class ProjectListView(APIView):
    """
    GET  /api/projects -> projects in the caller's organisation (all roles)
    POST /api/projects -> create a project in the caller's organisation (Designer)
         body: {"name": "Oak Park"}
    """

    def get_permissions(self):
        return [IsDesigner()] if self.request.method == "POST" else [IsOrgMember()]

    def get(self, request):
        return Response(ProjectSerializer(projects_with_counts(request.user), many=True).data)

    def post(self, request):
        name = request.data.get("name")
        if not isinstance(name, str) or not name.strip():
            return error("Give the project a name.")
        name = " ".join(name.split())  # trim and collapse repeated spaces
        if len(name) > 200:
            return error("The project name is too long. Use at most 200 characters.")

        duplicate = "A project with this name already exists in your organisation."
        if scoping.projects_for(request.user).filter(name__iexact=name).exists():
            return error(duplicate, status.HTTP_409_CONFLICT)

        try:
            with transaction.atomic():
                # The organisation always comes from the logged-in user, never from the
                # request body, so a project can only be created in the caller's own organisation.
                project = Project.objects.create(organisation=request.user.organisation, name=name)
        except IntegrityError:
            # The unique (organisation, name) constraint is the last line of defence.
            return error(duplicate, status.HTTP_409_CONFLICT)

        project = projects_with_counts(request.user).get(pk=project.pk)
        return Response(ProjectSerializer(project).data, status=status.HTTP_201_CREATED)


class ProjectDetailView(APIView):
    """GET /api/projects/:id"""

    permission_classes = [IsOrgMember]

    def get(self, request, project_id):
        project = get_object_or_404(projects_with_counts(request.user), pk=project_id)
        return Response(ProjectSerializer(project).data)


class VersionListView(APIView):
    """
    GET  /api/projects/:id/versions -> version history (all roles)
    POST /api/projects/:id/versions -> upload a TXT or PDF as the next version (Designer)
    """

    parser_classes = [MultiPartParser, FormParser]

    def get_permissions(self):
        return [IsDesigner()] if self.request.method == "POST" else [IsOrgMember()]

    def get(self, request, project_id):
        project = get_object_or_404(scoping.projects_for(request.user), pk=project_id)
        versions = project.versions.select_related("uploaded_by")
        return Response(VersionSerializer(versions, many=True).data)

    def post(self, request, project_id):
        project = get_object_or_404(scoping.projects_for(request.user), pk=project_id)
        try:
            file_name, text = extract_text(request.FILES.get("file"))
        except UploadError as upload_error:
            return error(str(upload_error))

        try:
            with transaction.atomic():
                # Lock the project so two uploads at once cannot take the same number.
                scoping.projects_for(request.user).select_for_update().get(pk=project.pk)
                latest = project.versions.aggregate(latest=Max("version_number"))["latest"] or 0
                version = DocumentVersion.objects.create(
                    project=project,
                    version_number=latest + 1,
                    file_name=file_name,
                    content=text,
                    uploaded_by=request.user,
                )
        except IntegrityError:
            # The unique (project, version_number) constraint is the last line of defence.
            return error("Another upload finished at the same moment. Please try again.", status.HTTP_409_CONFLICT)
        return Response(VersionSerializer(version).data, status=status.HTTP_201_CREATED)


class VersionDetailView(APIView):
    """GET /api/projects/:id/versions/:number -> one version including its full text."""

    permission_classes = [IsOrgMember]

    def get(self, request, project_id, version_number):
        version = get_object_or_404(
            scoping.versions_for(request.user).select_related("uploaded_by"),
            project_id=project_id,
            version_number=version_number,
        )
        return Response(VersionDetailSerializer(version).data)


# --- Comparisons -----------------------------------------------------------------

def _version_number(value):
    """Accept 2 or "2"; reject anything else (including true/false)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip()) or None
    return None


class ComparisonListView(APIView):
    """
    GET  /api/projects/:id/comparisons -> comparisons for the project (Designer, Reviewer)
    POST /api/projects/:id/comparisons -> run the AI between two versions (Designer)
         body: {"from_version": 1, "to_version": 2}   (version numbers of this project)
    """

    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_permissions(self):
        return [IsDesigner()] if self.request.method == "POST" else [IsDesignerOrReviewer()]

    def get(self, request, project_id):
        project = get_object_or_404(scoping.projects_for(request.user), pk=project_id)
        comparisons = with_comparison_details(scoping.comparisons_for(request.user).filter(project=project))
        return Response(ComparisonSerializer(comparisons, many=True).data)

    def post(self, request, project_id):
        project = get_object_or_404(scoping.projects_for(request.user), pk=project_id)

        from_number = _version_number(request.data.get("from_version"))
        to_number = _version_number(request.data.get("to_version"))
        if from_number is None or to_number is None:
            return error("Give from_version and to_version as version numbers, for example 1 and 2.")
        if from_number == to_number:
            return error("Choose two different versions to compare.")
        if from_number > to_number:
            return error("from_version must be the earlier version and to_version the later one.")

        # Versions are looked up inside this project only, so a number can never
        # point at another project's or another organisation's document.
        versions = {v.version_number: v for v in project.versions.filter(version_number__in=[from_number, to_number])}
        missing = [n for n in (from_number, to_number) if n not in versions]
        if missing:
            return error(f"Version {missing[0]} does not exist in this project. Upload it first.")

        existing = scoping.comparisons_for(request.user).filter(
            from_version=versions[from_number], to_version=versions[to_number]
        ).first()
        if existing is not None:
            if existing.status == Comparison.Status.FAILED:
                return error(
                    "This comparison failed earlier. Use retry on it instead of starting a new one.",
                    status.HTTP_409_CONFLICT,
                )
            return error("These two versions have already been compared.", status.HTTP_409_CONFLICT)

        try:
            comparison = Comparison.objects.create(
                project=project,
                from_version=versions[from_number],
                to_version=versions[to_number],
                created_by=request.user,
            )
        except IntegrityError:
            return error("These two versions have already been compared.", status.HTTP_409_CONFLICT)

        # The comparison row is saved before the AI is called, so a failure or
        # timeout still leaves a record that can be retried.
        ai_compare.run_comparison(comparison)
        comparison = with_comparison_details(scoping.comparisons_for(request.user)).get(pk=comparison.pk)
        return Response(ComparisonSerializer(comparison).data, status=status.HTTP_201_CREATED)


class ComparisonDetailView(APIView):
    """GET /api/comparisons/:id"""

    permission_classes = [IsDesignerOrReviewer]

    def get(self, request, comparison_id):
        comparison = get_object_or_404(
            with_comparison_details(scoping.comparisons_for(request.user)), pk=comparison_id
        )
        return Response(ComparisonSerializer(comparison).data)


class ComparisonRetryView(APIView):
    """POST /api/comparisons/:id/retry -> run a FAILED comparison again (Designer)."""

    permission_classes = [IsDesigner]

    def post(self, request, comparison_id):
        comparison = get_object_or_404(scoping.comparisons_for(request.user), pk=comparison_id)

        # Flip failed -> pending in a single UPDATE. If two retries arrive together
        # only one of them changes a row, so the AI result is never saved twice.
        claimed = scoping.comparisons_for(request.user).filter(
            pk=comparison.pk, status=Comparison.Status.FAILED
        ).update(status=Comparison.Status.PENDING, error_message="")
        if not claimed:
            return error("Only a failed comparison can be retried.", status.HTTP_409_CONFLICT)

        comparison = scoping.comparisons_for(request.user).select_related("from_version", "to_version").get(pk=comparison.pk)
        ai_compare.run_comparison(comparison)
        comparison = with_comparison_details(scoping.comparisons_for(request.user)).get(pk=comparison.pk)
        return Response(ComparisonSerializer(comparison).data)


# --- Review ------------------------------------------------------------------------

class ChangeListView(APIView):
    """GET /api/changes?status=pending|approved|rejected  (Designer, Reviewer)"""

    permission_classes = [IsDesignerOrReviewer]

    def get(self, request):
        changes = with_change_details(scoping.changes_for(request.user))
        wanted = request.query_params.get("status")
        if wanted:
            if wanted not in Change.Status.values:
                return error("status must be pending, approved or rejected.")
            changes = changes.filter(status=wanted)
        project_id = request.query_params.get("project")
        if project_id:
            if not project_id.isdigit():
                return error("project must be a project id.")
            changes = changes.filter(comparison__project_id=int(project_id))
        return Response(ChangeSerializer(changes, many=True).data)


class ChangeDecisionView(APIView):
    """
    POST /api/changes/:id/decision  {"decision": "approved"|"rejected", "comment": "..."}
    Reviewer only. This is the only way a change's status can move.
    """

    permission_classes = [IsReviewer]

    def post(self, request, change_id):
        verdict = request.data.get("decision")
        comment = request.data.get("comment", "")
        if not isinstance(verdict, str) or not isinstance(comment, (str, type(None))):
            return error("Send decision ('approved' or 'rejected') and an optional comment as text.")
        # Accept the short forms too.
        verdict = {"approve": "approved", "reject": "rejected"}.get(verdict.strip().lower(), verdict.strip().lower())
        try:
            change = decide(change_id, request.user, verdict, comment)
        except DecisionError as decision_error:
            return error(str(decision_error), decision_error.status_code)
        change = with_change_details(scoping.changes_for(request.user)).get(pk=change.pk)
        return Response(ChangeSerializer(change).data)


class ChangeHistoryView(APIView):
    """GET /api/changes/:id/history -> the change and every decision made on it."""

    permission_classes = [IsDesignerOrReviewer]

    def get(self, request, change_id):
        change = get_object_or_404(with_change_details(scoping.changes_for(request.user)), pk=change_id)
        return Response({
            "change": ChangeSerializer(change).data,
            "history": DecisionSerializer(change.decisions.all(), many=True).data,
        })


# --- Feed and alerts ---------------------------------------------------------------

class FeedView(APIView):
    """
    GET /api/feed -> approved changes only, newest first (all roles).
    Marketing and Sales users see the changes that affect their own department.
    """

    permission_classes = [IsOrgMember]

    def get(self, request):
        user = request.user
        changes = with_change_details(scoping.changes_for(user)).filter(status=Change.Status.APPROVED)
        if user.role in (User.Role.MARKETING, User.Role.SALES):
            changes = changes.filter(Q(department=user.role) | Q(department=Change.Department.BOTH))
        return Response(ChangeSerializer(changes.order_by("-id"), many=True).data)


def _department_alerts(user):
    """Alerts for the caller's organisation AND the caller's own department."""
    return scoping.alerts_for(user).filter(department=user.role)


class AlertListView(APIView):
    """GET /api/alerts -> alerts for the caller's department (Marketing, Sales)."""

    permission_classes = [IsDepartmentUser]

    def get(self, request):
        alerts = _department_alerts(request.user).select_related(
            *[f"change__{name}" for name in CHANGE_RELATED]
        ).prefetch_related("change__decisions__reviewer")
        return Response({
            "unread_count": sum(1 for alert in alerts if not alert.is_read),
            "alerts": AlertSerializer(alerts, many=True).data,
        })


class AlertReadView(APIView):
    """POST /api/alerts/:id/read -> mark one alert as read."""

    permission_classes = [IsDepartmentUser]

    def post(self, request, alert_id):
        alert = get_object_or_404(_department_alerts(request.user), pk=alert_id)
        if not alert.is_read:
            alert.is_read = True
            alert.save(update_fields=["is_read"])
        return Response({"id": alert.id, "is_read": True})
