"""Shared setup for the tests: the same demo organisations the seed command creates."""

import json
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient, APITestCase

from core.management.commands.onboard_org import onboard_organisation
from core.management.commands.seed_demo import DEMO_ORGANISATIONS
from core.models import DocumentVersion, Project, User

SAMPLE_DIR = Path(__file__).resolve().parent.parent.parent / "sample_data"
V1_TEXT = (SAMPLE_DIR / "cedar_heights_v1.txt").read_text()
V2_TEXT = (SAMPLE_DIR / "cedar_heights_v2.txt").read_text()

# What a well-behaved AI returns for Cedar Heights v1 -> v2.
GOOD_CHANGES = [
    {
        "field": "Entrance facade",
        "old_value": "limestone",
        "new_value": "terracotta",
        "evidence_old": "The entrance facade is finished in limestone with bronze trim.",
        "evidence_new": "The entrance facade is finished in terracotta with bronze trim.",
        "department": "marketing",
        "suggested_action": "Update renders and brochure copy to show terracotta.",
        "is_inferred": True,
    },
    {
        "field": "Clubhouse area",
        "old_value": "1,200 sqm",
        "new_value": "1,350 sqm",
        "evidence_old": "The clubhouse area is 1,200 sqm",
        "evidence_new": "The clubhouse area is 1,350 sqm",
        "department": "both",
        "suggested_action": "Update the amenity area in all sales and marketing material.",
        "is_inferred": True,
    },
    {
        "field": "Sales gallery opening",
        "old_value": "15 March 2027",
        "new_value": "22 March 2027",
        "evidence_old": "The sales gallery opens on 15 March 2027.",
        "evidence_new": "The sales gallery opens on 22 March 2027.",
        "department": "sales",
        "suggested_action": "Move the launch invitations to 22 March 2027.",
        "is_inferred": True,
    },
]

# A change the AI made up: neither quote exists in the documents.
INVENTED_CHANGE = {
    "field": "Parking levels",
    "old_value": "2 basements",
    "new_value": "3 basements",
    "evidence_old": "Parking is provided on 2 basement levels.",
    "evidence_new": "Parking is provided on 3 basement levels.",
    "department": "sales",
    "suggested_action": "Update the parking count in the sales deck.",
    "is_inferred": True,
}


def ai_reply(changes):
    """The raw JSON string the OpenAI call would return."""
    return json.dumps({"changes": changes})


def txt_upload(text, name="brief.txt"):
    return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/plain")


class DeskTestCase(APITestCase):
    """Creates Alpha and Beta through the real onboarding function."""

    @classmethod
    def setUpTestData(cls):
        for config in DEMO_ORGANISATIONS:
            onboard_organisation(password="test-pass-123", **config)
        cls.alpha_project = Project.objects.get(name="Cedar Heights")
        cls.beta_project = Project.objects.get(name="Maple Court")
        cls.alpha_designer = User.objects.get(username="alpha_designer")
        cls.alpha_reviewer = User.objects.get(username="alpha_reviewer")
        cls.alpha_marketing = User.objects.get(username="alpha_marketing")
        cls.alpha_sales = User.objects.get(username="alpha_sales")
        cls.beta_reviewer = User.objects.get(username="beta_reviewer")

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def add_alpha_versions(self):
        """Store Cedar Heights v1 and v2 directly, for tests that start after upload."""
        v1 = DocumentVersion.objects.create(
            project=self.alpha_project, version_number=1, file_name="v1.txt",
            content=V1_TEXT, uploaded_by=self.alpha_designer,
        )
        v2 = DocumentVersion.objects.create(
            project=self.alpha_project, version_number=2, file_name="v2.txt",
            content=V2_TEXT, uploaded_by=self.alpha_designer,
        )
        return v1, v2
