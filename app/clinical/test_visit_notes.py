from datetime import timedelta
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from accounts.models import Role, StaffUser

from . import visit_notes, visit_views, vitals
from .visit_forms import AddendumForm, DiagnosisForm, NoteForm, TakeoverForm


class VisitNoteContractTests(SimpleTestCase):
    def test_save_binds_original_version_and_checks_output(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        version = bytes.fromhex("0102030405060708")
        form = NoteForm({"note": "Synthetic draft", "row_version": version.hex()})
        with patch.object(visit_notes, "_call", return_value=[(bytearray(version),)]) as call:
            self.assertEqual(visit_notes.save_note(actor, 5, form), version)
        alias, sql, params = call.call_args.args
        self.assertEqual(alias, "rt_provider")
        self.assertEqual(params, (7, 5, "Synthetic draft", None, None, version))
        self.assertIn("usp_Note_Save", sql)
        self.assertEqual(call.call_args.kwargs["expected_columns"], ("NewRowVer",))

    def test_note_save_refuses_invalid_output(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        with patch.object(visit_notes, "_call", return_value=[(None,)]):
            with self.assertRaises(vitals.VitalsUnavailable):
                visit_notes.save_note(actor, 5, NoteForm({"note": "Synthetic draft"}))

    def test_note_write_dispatch_does_not_read_assignment(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        request = RequestFactory().post("/", {"action": "save_draft", "note": "Synthetic draft"})
        request.user = actor
        dispatch = {"save_draft": (NoteForm, self.enterContext(patch.object(visit_notes, "save_note")))}
        self.enterContext(patch.object(visit_views, "_DETAIL_WRITES", dispatch))
        read = self.enterContext(patch.object(visit_notes, "read_visit"))
        response = visit_views._detail(request, {"handle": "patient-handle", "visit": "visit-handle"}, 3, 5)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(dispatch["save_draft"][1].call_args.args[:2], (actor, 5))
        read.assert_not_called()

    def test_addendum_length_matches_sql_utf16_limit(self):
        form = AddendumForm({"text": "😀" * 2001})
        self.assertFalse(form.is_valid())

    def test_addendum_invalid_after_claim_gets_a_fresh_receipt(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        request = RequestFactory().post("/", {
            "action": "add_addendum", "text": "Synthetic addendum", "receipt": "used-receipt",
        })
        request.user = actor
        write = self.enterContext(patch.object(visit_notes, "add_addendum", side_effect=vitals.VitalsInvalid))
        self.enterContext(patch.dict(
            visit_views._DETAIL_WRITES, {"add_addendum": (AddendumForm, write)},
        ))
        self.enterContext(patch.object(visit_views, "_has_claim", return_value=True))
        self.enterContext(patch.object(visit_views, "_visit_context", return_value={
            "visit_note": {}, "diagnoses": [], "can_edit_note": False, "can_append": True,
        }))
        self.enterContext(patch.object(visit_views.amendments, "list_amendments", return_value=[]))
        self.enterContext(patch("clinical.intake.get_intake", return_value={}))
        issue = self.enterContext(patch.object(visit_views, "_issue", return_value="fresh-receipt"))
        render = self.enterContext(patch.object(visit_views, "render"))

        visit_views._detail(request, {"handle": "patient-handle", "visit": "visit-handle"}, 3, 5)

        context = render.call_args.args[2]
        self.assertEqual(render.call_args.kwargs["status"], 400)
        self.assertEqual(context["addendum_form"]["text"].value(), "Synthetic addendum")
        self.assertEqual(context["addendum_receipt"], "fresh-receipt")
        self.assertEqual(issue.call_args.kwargs["ttl"], timedelta(minutes=30))

    def test_takeover_reason_requires_ten_characters(self):
        self.assertFalse(TakeoverForm({"reason": "  Short  ", "expected_provider": 4}).is_valid())
        self.assertTrue(TakeoverForm({"reason": "Synthetic clinician coverage", "expected_provider": 4}).is_valid())

    def test_takeover_binds_the_provider_from_the_form(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        form = TakeoverForm({"reason": "Synthetic clinician coverage", "expected_provider": 4})
        with patch.object(visit_notes, "_call") as call:
            visit_notes.take_over(actor, 5, form)
        alias, sql, params = call.call_args.args
        self.assertEqual(alias, "rt_provider")
        self.assertIn("@ExpectedProviderStaffUserId = %s", sql)
        self.assertEqual(params, (7, 5, "Synthetic clinician coverage", 4))

    def test_signed_diagnosis_requires_reason_before_the_write(self):
        request = RequestFactory().post("/", {"diagnosis_code": "I10", "sequence": "2", "reason": "   "})
        request.user = StaffUser(pk=7, role_code=Role.PROVIDER)
        write = self.enterContext(patch.object(visit_notes, "save_diagnosis"))
        self.enterContext(patch.dict(visit_views._DETAIL_WRITES, {"save_diagnosis": (DiagnosisForm, write)}))
        self.enterContext(patch.object(visit_notes, "read_encounter", return_value={"Status": "Signed"}))

        form, status, _ = visit_views._submit_detail(request, 3, 5, "save_diagnosis")

        self.assertEqual(status, 400)
        self.assertIn("reason", form.errors)
        write.assert_not_called()
