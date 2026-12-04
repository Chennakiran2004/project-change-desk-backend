"""
Automated test 2: workflow and AI parsing, with the OpenAI call mocked.

Covers upload -> compare -> pending -> review -> feed and alerts, plus the
failure paths: invented evidence, bad AI output, timeouts, retry, bad uploads.
"""

from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import Alert, Change, Comparison, Decision, DocumentVersion
from core.services.ai_compare import ComparisonError, department_stated

from .helpers import GOOD_CHANGES, INVENTED_CHANGE, V1_TEXT, V2_TEXT, DeskTestCase, ai_reply, txt_upload

OPENAI = "core.services.ai_compare.call_openai"


class WorkflowTestCase(DeskTestCase):

    def compare(self, reply=None, side_effect=None, from_version=1, to_version=2):
        """Run a comparison as the Alpha Designer with the OpenAI call mocked."""
        if reply is None and side_effect is None:
            reply = ai_reply(GOOD_CHANGES)
        with patch(OPENAI, return_value=reply, side_effect=side_effect):
            return self.as_user(self.alpha_designer).post(
                f"/api/projects/{self.alpha_project.id}/comparisons",
                {"from_version": from_version, "to_version": to_version}, format="json",
            )

    def decide(self, change, decision, comment="", user=None):
        return self.as_user(user or self.alpha_reviewer).post(
            f"/api/changes/{change.id}/decision", {"decision": decision, "comment": comment}, format="json"
        )


class ComparisonTests(WorkflowTestCase):

    def setUp(self):
        self.add_alpha_versions()

    # --- The two cases named in the brief -------------------------------------

    def test_cedar_heights_comparison_saves_three_pending_changes(self):
        response = self.compare()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "complete")

        changes = Change.objects.all()
        self.assertEqual(changes.count(), 3)
        self.assertEqual({c.status for c in changes}, {"pending"})
        self.assertEqual(
            {(c.field, c.old_value, c.new_value) for c in changes},
            {
                ("Entrance facade", "limestone", "terracotta"),
                ("Clubhouse area", "1,200 sqm", "1,350 sqm"),
                ("Sales gallery opening", "15 March 2027", "22 March 2027"),
            },
        )
        # Department impact is not stated in the brief, so every one is labelled inferred.
        self.assertTrue(all(c.is_inferred for c in changes))
        # Nothing is published before review.
        self.assertEqual(Alert.objects.count(), 0)
        self.assertEqual(self.as_user(self.alpha_marketing).get("/api/feed").json(), [])

    def test_change_with_invented_evidence_is_not_saved(self):
        response = self.compare(reply=ai_reply(GOOD_CHANGES + [INVENTED_CHANGE]))
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["status"], "complete")
        self.assertEqual(body["discarded_count"], 1)

        self.assertEqual(Change.objects.count(), 3)
        self.assertFalse(Change.objects.filter(field="Parking levels").exists())

    # --- Other evidence cases ----------------------------------------------------

    def test_evidence_must_come_from_the_right_version(self):
        # Quotes are real but swapped: the "old" quote only exists in the new version.
        swapped = dict(
            GOOD_CHANGES[0],
            evidence_old=GOOD_CHANGES[0]["evidence_new"],
            evidence_new=GOOD_CHANGES[0]["evidence_old"],
        )
        self.compare(reply=ai_reply([swapped]))
        self.assertEqual(Change.objects.count(), 0)
        self.assertEqual(Comparison.objects.get().discarded_count, 1)

    def test_evidence_match_ignores_line_breaks_only(self):
        wrapped = dict(GOOD_CHANGES[0], evidence_old="The entrance facade is finished\n  in limestone with bronze trim.")
        self.compare(reply=ai_reply([wrapped]))
        self.assertEqual(Change.objects.count(), 1)

    # --- Inferred label ----------------------------------------------------------

    def test_ai_cannot_claim_an_unstated_department_impact_is_stated(self):
        # The model says "not inferred" for the sales gallery date, but the brief
        # never tells the Sales team to act. The server labels it inferred anyway.
        overconfident = dict(GOOD_CHANGES[2], is_inferred=False)
        self.compare(reply=ai_reply([overconfident]))
        change = Change.objects.get()
        self.assertEqual(change.department, "sales")
        self.assertTrue(change.is_inferred)

    def test_department_is_stated_only_when_the_brief_names_it_explicitly(self):
        # A topic that merely contains the word is not a statement.
        self.assertFalse(department_stated("sales", "Sales gallery opening: 22 March 2027."))
        self.assertFalse(department_stated("sales", "Inform sales gallery visitors of the new date."))
        self.assertFalse(department_stated("marketing", V2_TEXT))
        # An explicit instruction or impact line is.
        self.assertTrue(department_stated("sales", "Sales team must reissue the price list."))
        self.assertTrue(department_stated("marketing", "Marketing should update the brochure."))
        self.assertTrue(department_stated("sales", "Please notify Sales."))
        # "both" needs both departments named.
        self.assertFalse(department_stated("both", "Marketing must update the brochure."))
        self.assertTrue(department_stated("both", "Affected: Marketing and Sales."))

    # --- Failure and retry ---------------------------------------------------------

    def test_timeout_marks_failed_keeps_versions_and_can_be_retried(self):
        response = self.compare(side_effect=ComparisonError("The AI service took too long to answer. Please retry."))
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["status"], "failed")
        self.assertTrue(body["can_retry"])
        self.assertIn("too long", body["error_message"])
        self.assertEqual(Change.objects.count(), 0)
        self.assertEqual(DocumentVersion.objects.count(), 2)

        with patch(OPENAI, return_value=ai_reply(GOOD_CHANGES)):
            retry = self.as_user(self.alpha_designer).post(f"/api/comparisons/{body['id']}/retry")
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json()["status"], "complete")
        self.assertEqual(retry.json()["error_message"], "")
        self.assertEqual(Comparison.objects.count(), 1)
        self.assertEqual(Change.objects.count(), 3)

    def test_unexpected_exception_is_a_failed_comparison_not_a_crash(self):
        response = self.compare(side_effect=RuntimeError("boom"))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "failed")
        self.assertNotIn("boom", response.json()["error_message"])

    def test_bad_ai_output_is_a_failed_comparison(self):
        bad_replies = {
            "not json": "Sure! Here are the changes:",
            "wrong shape": '{"result": []}',
            "missing field": ai_reply([{k: v for k, v in GOOD_CHANGES[0].items() if k != "evidence_new"}]),
            "bad department": ai_reply([dict(GOOD_CHANGES[0], department="finance")]),
            "wrong type": ai_reply([dict(GOOD_CHANGES[0], is_inferred="maybe")]),
            "blank value": ai_reply([dict(GOOD_CHANGES[0], new_value="  ")]),
        }
        for label, reply in bad_replies.items():
            Comparison.objects.all().delete()
            response = self.compare(reply=reply)
            self.assertEqual(response.json()["status"], "failed", label)
            self.assertEqual(Change.objects.count(), 0, label)

    def test_one_bad_item_fails_the_whole_answer_and_saves_nothing(self):
        reply = ai_reply(GOOD_CHANGES + [dict(GOOD_CHANGES[0], department="finance")])
        self.assertEqual(self.compare(reply=reply).json()["status"], "failed")
        self.assertEqual(Change.objects.count(), 0)

    def test_missing_api_key_is_a_failed_comparison(self):
        with self.settings(OPENAI_API_KEY=""):
            response = self.as_user(self.alpha_designer).post(
                f"/api/projects/{self.alpha_project.id}/comparisons",
                {"from_version": 1, "to_version": 2}, format="json",
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "failed")

    def test_only_failed_comparisons_can_be_retried(self):
        comparison_id = self.compare().json()["id"]
        with patch(OPENAI, return_value=ai_reply(GOOD_CHANGES)) as mocked:
            retry = self.as_user(self.alpha_designer).post(f"/api/comparisons/{comparison_id}/retry")
        self.assertEqual(retry.status_code, 409)
        mocked.assert_not_called()
        self.assertEqual(Change.objects.count(), 3)

    def test_same_pair_cannot_be_compared_twice(self):
        self.compare()
        self.assertEqual(self.compare().status_code, 409)
        self.assertEqual(Change.objects.count(), 3)

    # --- Bad comparison requests -----------------------------------------------------

    def test_comparison_request_validation(self):
        cases = [
            (1, 9, "does not exist"),      # missing version
            (1, 1, "different"),           # same version twice
            (2, 1, "earlier"),             # wrong order
            ("abc", 2, "version numbers"), # not a number
            (None, 2, "version numbers"),  # not given
        ]
        for from_version, to_version, expected in cases:
            response = self.compare(from_version=from_version, to_version=to_version)
            self.assertEqual(response.status_code, 400, (from_version, to_version))
            self.assertIn(expected, response.json()["detail"])
        self.assertEqual(Comparison.objects.count(), 0)


class UploadTests(WorkflowTestCase):

    def upload(self, file, user=None):
        return self.as_user(user or self.alpha_designer).post(
            f"/api/projects/{self.alpha_project.id}/versions", {"file": file}, format="multipart"
        )

    def test_versions_are_numbered_and_never_overwritten(self):
        first = self.upload(txt_upload(V1_TEXT, "v1.txt"))
        second = self.upload(txt_upload(V2_TEXT, "v2.txt"))
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual((first.json()["version_number"], second.json()["version_number"]), (1, 2))
        self.assertEqual(second.json()["uploaded_by"], "alpha_designer")

        history = self.as_user(self.alpha_marketing).get(f"/api/projects/{self.alpha_project.id}/versions").json()
        self.assertEqual([v["version_number"] for v in history], [1, 2])

        # Version 1 is still readable, unchanged, after version 2 exists.
        v1 = self.as_user(self.alpha_reviewer).get(f"/api/projects/{self.alpha_project.id}/versions/1").json()
        self.assertEqual(v1["content"], V1_TEXT)

    def test_version_numbers_are_per_project(self):
        self.upload(txt_upload(V1_TEXT))
        DocumentVersion.objects.create(
            project=self.beta_project, version_number=1, file_name="b.txt",
            content="Maple Court brief", uploaded_by=self.beta_reviewer,
        )
        self.assertEqual(self.upload(txt_upload(V2_TEXT)).json()["version_number"], 2)

    def test_invalid_uploads_are_rejected_with_a_message(self):
        bad_files = {
            "wrong type": SimpleUploadedFile("brief.docx", b"hello", content_type="application/msword"),
            "empty": SimpleUploadedFile("brief.txt", b"", content_type="text/plain"),
            "whitespace only": SimpleUploadedFile("brief.txt", b"  \n\n ", content_type="text/plain"),
            "binary as txt": SimpleUploadedFile("brief.txt", b"\xff\xfe\x00\x81binary", content_type="text/plain"),
            "fake pdf": SimpleUploadedFile("brief.pdf", b"this is not a pdf", content_type="application/pdf"),
            "broken pdf": SimpleUploadedFile("brief.pdf", b"%PDF-1.7 garbage", content_type="application/pdf"),
        }
        for label, file in bad_files.items():
            response = self.upload(file)
            self.assertEqual(response.status_code, 400, label)
            self.assertTrue(response.json()["detail"], label)
        self.assertEqual(DocumentVersion.objects.count(), 0)

    def test_missing_file_and_oversized_file(self):
        response = self.as_user(self.alpha_designer).post(
            f"/api/projects/{self.alpha_project.id}/versions", {}, format="multipart"
        )
        self.assertEqual(response.status_code, 400)
        with self.settings(MAX_UPLOAD_BYTES=10):
            self.assertEqual(self.upload(txt_upload("more than ten bytes")).status_code, 400)
        self.assertEqual(DocumentVersion.objects.count(), 0)

    def test_pdf_without_text_is_rejected_and_pdf_with_text_is_accepted(self):
        import io

        from pypdf import PdfWriter

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        buffer = io.BytesIO()
        writer.write(buffer)
        response = self.upload(SimpleUploadedFile("scan.pdf", buffer.getvalue(), content_type="application/pdf"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("No text", response.json()["detail"])

        with patch("core.services.documents.PdfReader") as reader:
            reader.return_value.is_encrypted = False
            reader.return_value.pages = [type("Page", (), {"extract_text": lambda self: V1_TEXT})()]
            response = self.upload(SimpleUploadedFile("brief.pdf", b"%PDF-1.7 x", content_type="application/pdf"))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(DocumentVersion.objects.get().content, V1_TEXT)


class ReviewTests(WorkflowTestCase):

    def setUp(self):
        self.add_alpha_versions()
        self.compare()
        self.facade = Change.objects.get(field="Entrance facade")    # marketing
        self.clubhouse = Change.objects.get(field="Clubhouse area")  # both
        self.gallery = Change.objects.get(field="Sales gallery opening")  # sales

    def test_pending_list_shows_evidence_to_designer_and_reviewer(self):
        for user in (self.alpha_designer, self.alpha_reviewer):
            pending = self.as_user(user).get("/api/changes?status=pending").json()
            self.assertEqual(len(pending), 3)
            self.assertEqual(pending[0]["project"]["name"], "Cedar Heights")
            self.assertIn("limestone", pending[0]["evidence_old"])
            self.assertIsNone(pending[0]["decision"])

    def test_approval_publishes_to_feed_and_alerts_the_department(self):
        response = self.decide(self.facade, "approved", "Confirmed with design")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "approved")

        marketing = self.as_user(self.alpha_marketing)
        feed = marketing.get("/api/feed").json()
        self.assertEqual([c["field"] for c in feed], ["Entrance facade"])

        alerts = marketing.get("/api/alerts").json()
        self.assertEqual(alerts["unread_count"], 1)
        self.assertEqual(alerts["alerts"][0]["change"]["new_value"], "terracotta")
        self.assertTrue(alerts["alerts"][0]["change"]["is_inferred"])

        # A Marketing-only change creates no Sales alert.
        self.assertEqual(self.as_user(self.alpha_sales).get("/api/alerts").json()["alerts"], [])
        # The pending list no longer contains it.
        self.assertEqual(len(self.as_user(self.alpha_reviewer).get("/api/changes?status=pending").json()), 2)

    def test_change_for_both_departments_alerts_each_one(self):
        self.decide(self.clubhouse, "approved", "ok")
        self.assertEqual(
            sorted(Alert.objects.values_list("department", flat=True)), ["marketing", "sales"]
        )
        for user in (self.alpha_marketing, self.alpha_sales):
            self.assertEqual(self.as_user(user).get("/api/alerts").json()["unread_count"], 1)

    def test_department_users_only_see_their_own_departments_changes(self):
        self.decide(self.facade, "approved", "ok")
        self.decide(self.gallery, "approved", "ok")
        marketing_feed = self.as_user(self.alpha_marketing).get("/api/feed").json()
        sales_feed = self.as_user(self.alpha_sales).get("/api/feed").json()
        self.assertEqual([c["field"] for c in marketing_feed], ["Entrance facade"])
        self.assertEqual([c["field"] for c in sales_feed], ["Sales gallery opening"])
        # Designers and reviewers see every approved change.
        self.assertEqual(len(self.as_user(self.alpha_designer).get("/api/feed").json()), 2)

    def test_rejection_stays_in_history_and_is_never_published(self):
        response = self.decide(self.facade, "rejected", "Facade change not signed off")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Alert.objects.count(), 0)
        self.assertEqual(self.as_user(self.alpha_marketing).get("/api/feed").json(), [])

        history = self.as_user(self.alpha_designer).get(f"/api/changes/{self.facade.id}/history").json()
        self.assertEqual(history["change"]["status"], "rejected")
        self.assertEqual(len(history["history"]), 1)
        entry = history["history"][0]
        self.assertEqual(
            (entry["decision"], entry["reviewer"], entry["comment"]),
            ("rejected", "alpha_reviewer", "Facade change not signed off"),
        )
        self.assertTrue(entry["created_at"])

    def test_decided_change_cannot_be_decided_again(self):
        self.decide(self.facade, "rejected", "no")
        again = self.decide(self.facade, "approved", "changed my mind")
        self.assertEqual(again.status_code, 409)
        self.facade.refresh_from_db()
        self.assertEqual(self.facade.status, "rejected")
        self.assertEqual(Decision.objects.count(), 1)
        self.assertEqual(Alert.objects.count(), 0)

    def test_reject_comment_rule_comes_from_organisation_settings(self):
        # Alpha requires a comment on rejection.
        response = self.decide(self.facade, "rejected", "   ")
        self.assertEqual(response.status_code, 400)
        self.facade.refresh_from_db()
        self.assertEqual(self.facade.status, "pending")
        self.assertEqual(Decision.objects.count(), 0)

        # Beta does not: same code, different configuration row.
        v1 = DocumentVersion.objects.create(
            project=self.beta_project, version_number=1, file_name="a.txt", content="a", uploaded_by=self.beta_reviewer
        )
        v2 = DocumentVersion.objects.create(
            project=self.beta_project, version_number=2, file_name="b.txt", content="b", uploaded_by=self.beta_reviewer
        )
        comparison = Comparison.objects.create(
            project=self.beta_project, from_version=v1, to_version=v2,
            created_by=self.beta_reviewer, status=Comparison.Status.COMPLETE,
        )
        beta_change = Change.objects.create(
            comparison=comparison, field="Lobby", old_value="a", new_value="b",
            evidence_old="a", evidence_new="b", department="marketing", suggested_action="Update.",
        )
        response = self.decide(beta_change, "rejected", "", user=self.beta_reviewer)
        self.assertEqual(response.status_code, 200)

    def test_invalid_decision_value_is_rejected(self):
        for value in ("maybe", "", None, 5, "pending"):
            response = self.decide(self.facade, value, "x")
            self.assertEqual(response.status_code, 400, value)
        self.facade.refresh_from_db()
        self.assertEqual(self.facade.status, "pending")

    def test_alert_can_be_marked_read_only_by_its_department(self):
        self.decide(self.facade, "approved", "ok")
        alert = Alert.objects.get()
        self.assertEqual(self.as_user(self.alpha_sales).post(f"/api/alerts/{alert.id}/read").status_code, 404)
        self.assertEqual(self.as_user(self.alpha_marketing).post(f"/api/alerts/{alert.id}/read").status_code, 200)
        self.assertEqual(self.as_user(self.alpha_marketing).get("/api/alerts").json()["unread_count"], 0)
