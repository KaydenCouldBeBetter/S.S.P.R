from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from accounts.models import Role, StaffUser

from . import visit_notes, visit_views, vitals
from .visit_forms import AddendumForm, NoteForm, TakeoverForm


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

    def test_takeover_reason_requires_ten_characters(self):
        self.assertFalse(TakeoverForm({"reason": "  Short  "}).is_valid())
        self.assertTrue(TakeoverForm({"reason": "Synthetic clinician coverage"}).is_valid())
