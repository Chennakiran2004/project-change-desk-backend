"""
Automated test 1: access control.

- Organisation isolation: a Beta user asking for an Alpha record gets a 404.
- Role checks: the wrong role gets a 403, enforced on the server.
"""

from unittest.mock import patch

from rest_framework.test import APIClient

from core.models import Change, Comparison, Project

from .helpers import GOOD_CHANGES, DeskTestCase, ai_reply, txt_upload

OPENAI = "core.services.ai_compare.call_openai"


class AccessControlTests(DeskTestCase):

    def setUp(self):
        # One reviewed-ready comparison in Alpha, so there are real records to protect.
        self.add_alpha_versions()
        with patch(OPENAI, return_value=ai_reply(GOOD_CHANGES)):
            response = self.as_user(self.alpha_designer).post(
                f"/api/projects/{self.alpha_project.id}/comparisons",
                {"from_version": 1, "to_version": 2}, format="json",
            )
        self.assertEqual(response.status_code, 201)
        self.comparison = Comparison.objects.get()
        self.change = Change.objects.first()

    # --- The two cases named in the brief -------------------------------------

    def test_beta_reviewer_gets_404_for_alpha_project(self):
        beta = self.as_user(self.beta_reviewer)
        self.assertEqual(beta.get(f"/api/projects/{self.alpha_project.id}").status_code, 404)
        self.assertEqual(beta.get(f"/api/projects/{self.alpha_project.id}/versions").status_code, 404)

    def test_alpha_designer_gets_403_on_decision_endpoint(self):
        response = self.as_user(self.alpha_designer).post(
            f"/api/changes/{self.change.id}/decision",
            {"decision": "approved", "comment": "looks right"}, format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.change.refresh_from_db()
        self.assertEqual(self.change.status, Change.Status.PENDING)

    # --- Isolation on every other Alpha URL ------------------------------------

    def test_beta_reviewer_gets_404_for_every_alpha_record(self):
        beta = self.as_user(self.beta_reviewer)
        project, comparison, change = self.alpha_project.id, self.comparison.id, self.change.id
        for url in [
            f"/api/projects/{project}/versions/1",
            f"/api/projects/{project}/comparisons",
            f"/api/comparisons/{comparison}",
            f"/api/changes/{change}/history",
        ]:
            self.assertEqual(beta.get(url).status_code, 404, url)

        # A reviewer in Beta has the right role, but still cannot decide an Alpha change.
        response = beta.post(
            f"/api/changes/{change}/decision", {"decision": "approved", "comment": "x"}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        self.change.refresh_from_db()
        self.assertEqual(self.change.status, Change.Status.PENDING)

    def test_lists_only_contain_own_organisation(self):
        beta = self.as_user(self.beta_reviewer)
        projects = beta.get("/api/projects").json()
        self.assertEqual([p["name"] for p in projects], ["Maple Court"])
        self.assertEqual(beta.get("/api/changes?status=pending").json(), [])
        self.assertEqual(beta.get("/api/feed").json(), [])

    def test_approved_alpha_change_never_reaches_beta(self):
        self.as_user(self.alpha_reviewer).post(
            f"/api/changes/{self.change.id}/decision", {"decision": "approved", "comment": "ok"}, format="json"
        )
        self.assertEqual(self.as_user(self.beta_reviewer).get("/api/feed").json(), [])

    # --- Role checks -----------------------------------------------------------

    def test_only_designer_can_upload_and_compare(self):
        for user in (self.alpha_reviewer, self.alpha_marketing):
            client = self.as_user(user)
            upload = client.post(
                f"/api/projects/{self.alpha_project.id}/versions", {"file": txt_upload("text")}, format="multipart"
            )
            self.assertEqual(upload.status_code, 403, user.username)
            compare = client.post(
                f"/api/projects/{self.alpha_project.id}/comparisons",
                {"from_version": 1, "to_version": 2}, format="json",
            )
            self.assertEqual(compare.status_code, 403, user.username)
            retry = client.post(f"/api/comparisons/{self.comparison.id}/retry")
            self.assertEqual(retry.status_code, 403, user.username)

    def test_designer_creates_a_project_in_their_own_organisation_only(self):
        designer = self.as_user(self.alpha_designer)
        # An organisation sent by the client is ignored: the project lands in Alpha.
        response = designer.post(
            "/api/projects",
            {"name": "  Oak   Park ", "organisation": self.beta_project.organisation_id},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["name"], "Oak Park")
        self.assertEqual(response.data["version_count"], 0)
        created = Project.objects.get(pk=response.data["id"])
        self.assertEqual(created.organisation_id, self.alpha_project.organisation_id)

        # Alpha users see it; Beta does not, in the list or by direct id.
        alpha_names = [p["name"] for p in self.as_user(self.alpha_reviewer).get("/api/projects").data]
        self.assertIn("Oak Park", alpha_names)
        beta = self.as_user(self.beta_reviewer)
        self.assertEqual([p["name"] for p in beta.get("/api/projects").data], ["Maple Court"])
        self.assertEqual(beta.get(f"/api/projects/{created.id}").status_code, 404)

    def test_create_project_is_designer_only_and_validated(self):
        for user in (self.alpha_reviewer, self.alpha_marketing, self.alpha_sales, self.beta_reviewer):
            response = self.as_user(user).post("/api/projects", {"name": "Not allowed"}, format="json")
            self.assertEqual(response.status_code, 403, user.username)
        self.assertEqual(APIClient().post("/api/projects", {"name": "No token"}, format="json").status_code, 401)

        designer = self.as_user(self.alpha_designer)
        for bad in ({}, {"name": ""}, {"name": "   "}, {"name": 42}, {"name": "x" * 201}):
            self.assertEqual(designer.post("/api/projects", bad, format="json").status_code, 400, bad)
        # Same name in the same organisation, ignoring letter case.
        self.assertEqual(designer.post("/api/projects", {"name": "cedar heights"}, format="json").status_code, 409)
        # The same name in another organisation is not a clash.
        self.assertEqual(designer.post("/api/projects", {"name": "Maple Court"}, format="json").status_code, 201)
        self.assertEqual(Project.objects.count(), 3)

    def test_marketing_cannot_see_pending_changes_or_decide(self):
        marketing = self.as_user(self.alpha_marketing)
        self.assertEqual(marketing.get("/api/changes?status=pending").status_code, 403)
        self.assertEqual(marketing.get(f"/api/changes/{self.change.id}/history").status_code, 403)
        self.assertEqual(marketing.get(f"/api/comparisons/{self.comparison.id}").status_code, 403)
        response = marketing.post(
            f"/api/changes/{self.change.id}/decision", {"decision": "approved", "comment": "x"}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        # Nothing is approved yet, so the feed is empty for Marketing.
        self.assertEqual(marketing.get("/api/feed").json(), [])

    def test_alerts_are_for_department_users_only(self):
        self.assertEqual(self.as_user(self.alpha_designer).get("/api/alerts").status_code, 403)
        self.assertEqual(self.as_user(self.alpha_reviewer).get("/api/alerts").status_code, 403)
        self.assertEqual(self.as_user(self.alpha_marketing).get("/api/alerts").status_code, 200)

    # --- Authentication ---------------------------------------------------------

    def test_every_endpoint_needs_a_token(self):
        anonymous = APIClient()
        for url in ["/api/projects", "/api/changes", "/api/feed", "/api/alerts", "/api/auth/me"]:
            self.assertEqual(anonymous.get(url).status_code, 401, url)

    def test_login_returns_token_role_and_branding(self):
        client = APIClient()
        response = client.post(
            "/api/auth/login", {"username": "beta_reviewer", "password": "test-pass-123"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["role"], "reviewer")
        self.assertEqual(body["organisation"]["name"], "Beta")
        self.assertEqual(body["organisation"]["brand_color"], "#2e7d32")

        # The token works, and is scoped to Beta.
        client.credentials(HTTP_AUTHORIZATION=f"Token {body['token']}")
        self.assertEqual([p["name"] for p in client.get("/api/projects").json()], ["Maple Court"])

    def test_login_rejects_wrong_password(self):
        response = APIClient().post(
            "/api/auth/login", {"username": "alpha_designer", "password": "wrong"}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("token", response.json())
