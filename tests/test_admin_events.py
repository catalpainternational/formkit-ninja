"""
The admin pages for the events the database records about submissions.

The lists used to show only "SubmissionEvent object (1)", and an opened event only the stored
answers, so nobody could see what had happened to which submission.
"""

import uuid

import pghistory
import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from formkit_ninja.form_submission.events import context
from formkit_ninja.form_submission.models import SeparatedSubmission, Submission, SubmissionEventRecord
from formkit_ninja.form_submission.sinks import record_reset
from formkit_ninja.utils import short_uuid

pytestmark = pytest.mark.django_db

SubmissionEvent = Submission.pgh_event_model  # type: ignore[attr-defined]
SeparatedSubmissionEvent = SeparatedSubmission.pgh_event_model  # type: ignore[attr-defined]

ROW_EVENTS = (SubmissionEvent, SeparatedSubmissionEvent)
ALL_EVENTS = (*ROW_EVENTS, SubmissionEventRecord)
ROW_A, ROW_B = str(uuid.uuid4()), str(uuid.uuid4())


def _url(model, page: str, *args) -> str:
    return reverse(f"admin:formkit_ninja_{model._meta.model_name}_{page}", args=args)


def _submission(**kwargs) -> Submission:
    return Submission.objects.create(**{"form_type": "Household", "fields": {"village": "Dili"}, **kwargs})


def _listed(client, model, **params) -> list:
    response = client.get(_url(model, "changelist"), params)
    assert response.status_code == 200, response
    return list(response.context["cl"].result_list)


def _records(sub) -> list[SubmissionEventRecord]:
    return list(SubmissionEventRecord.objects.filter(submission=sub.pk).order_by("pk"))


def _admin_of(response):
    return response.context["adminform"].model_admin


def _changed(client, event) -> str:
    """The "What changed" part of the event's page, which must itself appear on the page."""
    response = client.get(_url(event, "change", event.pk))
    assert response.status_code == 200, response
    html = str(_admin_of(response).what_changed(event))
    assert html in response.content.decode()
    return html


def _cells(*texts: str) -> str:
    return "<tr>" + "".join(f'<td style="white-space: pre-wrap; overflow-wrap: anywhere">{text}</td>' for text in texts) + "</tr>"


def _last(model, obj):
    return model.objects.filter(pgh_obj_id=obj.pk).latest("pgh_id")


@pytest.mark.parametrize("model", ROW_EVENTS)
def test_list_says_what_happened_to_which_submission(admin_client, admin_user, model):
    sub = _submission(user=admin_user)
    html = admin_client.get(_url(model, "changelist")).content.decode()
    for text in ('field-action">insert<', short_uuid(sub.key), "Household", "New Submission", 'field-owner">admin<'):
        assert text in html
    assert " object (" not in html


@pytest.mark.parametrize("model", ROW_EVENTS)
def test_event_page_is_headed_with_what_happened_and_when(admin_client, model):
    sub = _submission()
    event = model.objects.get(pgh_obj_id=sub.key)
    model.objects.filter(pk=event.pk).update(pgh_created_at="2026-12-24T07:21:56Z")
    page = admin_client.get(_url(model, "change", event.pk)).content.decode()
    assert f"insert of Household {short_uuid(sub.key)}" in page
    assert " object (" not in page
    assert "2026-12-24 07:21:56" in page


def test_newest_event_is_first(admin_client):
    sub = _submission()
    sub.status = Submission.Status.VERIFIED
    sub.save()
    assert [e.pgh_label for e in _listed(admin_client, SubmissionEvent)] == ["update", "insert"]


@pytest.mark.parametrize("model", ROW_EVENTS)
def test_searching_a_key_finds_only_its_events_even_once_deleted(admin_client, model):
    sub, _other = _submission(), _submission()
    key = sub.key
    sub.delete()
    found = _listed(admin_client, model, q=str(key))
    assert {e.pgh_label for e in found} == {"insert", "delete"}
    assert {str(getattr(e, "submission_id", e.pgh_obj_id)) for e in found} == {str(key)}
    assert _listed(admin_client, model, q=short_uuid(key)) == found


def test_searching_a_row_id_finds_that_row(admin_client):
    sub = _submission(fields={"members": [{"uuid": ROW_A, "name": "Ana"}, {"uuid": ROW_B, "name": "Rui"}]})
    row = SeparatedSubmission.objects.filter(submission=sub, repeater_key="members").first()
    assert row is not None
    assert {e.pgh_obj_id for e in _listed(admin_client, SeparatedSubmissionEvent, q=str(row.pk))} == {row.pk}


@pytest.mark.parametrize("model", ALL_EVENTS)
def test_searching_other_text_matches_the_start_of_the_form_type(admin_client, model):
    _submission()
    _submission(form_type="School")
    assert len(_listed(admin_client, model, q=" ")) == 2
    assert {e.form_type for e in _listed(admin_client, model, q="house")} == {"Household"}
    assert _listed(admin_client, model, q="hold") == []
    assert _listed(admin_client, model, q="not-a-uuid") == []


@pytest.mark.parametrize("model", ROW_EVENTS)
def test_filters(admin_client, model):
    # Offered in the sidebar: Django accepts most of these links whether or not it offers them.
    offered = {spec.title for spec in admin_client.get(_url(model, "changelist")).context["cl"].filter_specs}
    assert offered >= {"label", "status", "time"}
    sub = _submission()
    _submission(form_type="School")
    sub.status = Submission.Status.VERIFIED
    sub.save()
    several_forms = admin_client.get(_url(model, "changelist")).context["cl"]
    assert "form type" in {spec.title for spec in several_forms.filter_specs}
    assert {e.pgh_label for e in _listed(admin_client, model, label="update")} == {"update"}
    assert {e.status for e in _listed(admin_client, model, status__exact=3)} == {3}
    assert {e.form_type for e in _listed(admin_client, model, form_type="School")} == {"School"}


def test_event_buttons_on_a_submission_still_filter_the_list(admin_client):
    sub, _other = _submission(), _submission()
    found = _listed(admin_client, SubmissionEvent, obj=f"formkit_ninja.Submission:{sub.key}", back="/admin/")
    assert {e.pgh_obj_id for e in found} == {sub.key}


def test_changed_answers_and_status_show_before_and_after(admin_client, admin_user):
    sub = _submission(fields={"village": "Dili", "houses": 4, "same": "kept"})
    sub.fields = {"village": "Baucau", "houses": 4, "same": "kept"}
    sub.status = Submission.Status.VERIFIED
    sub.user = admin_user
    sub.is_active = False
    sub.save()
    html = _changed(admin_client, _last(SubmissionEvent, sub))
    assert _cells("village", "Dili", "Baucau") in html
    assert _cells("Status", "New Submission", "Verified") in html
    assert _cells("Owner", "-", "admin") in html
    assert _cells("Is active", "True", "False") in html
    assert "houses" not in html and "same" not in html and "Form type" not in html


def test_an_event_is_compared_with_the_one_just_before_it(admin_client):
    sub, other = _submission(fields={"village": "one"}), _submission(fields={"village": "other"})
    for village in ("two", "three"):
        sub.fields = {"village": village}
        sub.save()
        other.fields = {"village": f"other {village}"}
        other.save()
    middle, last = SubmissionEvent.objects.filter(pgh_obj_id=sub.pk, pgh_label="update").order_by("pgh_id")
    assert _cells("village", "one", "two") in _changed(admin_client, middle)
    assert _cells("village", "two", "three") in _changed(admin_client, last)


def test_a_changed_type_is_visible(admin_client):
    sub = _submission(fields={"houses": "5"})
    sub.fields = {"houses": 5}
    sub.save()
    assert _cells("houses", "&quot;5&quot;", "5") in _changed(admin_client, _last(SubmissionEvent, sub))


def test_repeater_rows_added_removed_and_edited(admin_client):
    row_c = str(uuid.uuid4())
    sub = _submission(fields={"members": [{"uuid": ROW_A, "name": "Ana"}, {"uuid": ROW_B, "name": "Rui"}]})
    sub.fields = {"members": [{"uuid": ROW_B, "name": "Rui Costa"}, {"uuid": row_c, "name": "Eva"}]}
    sub.save()
    html = _changed(admin_client, _last(SubmissionEvent, sub))
    removed, added = (html.split(f"members &gt; row {short_uuid(row)}</td>")[1].split("</tr>")[0] for row in (ROW_A, row_c))
    assert "Ana" in removed and removed.endswith(">-</td>")
    assert "Eva" in added and ">-</td>" in added.split("Eva")[0]
    assert _cells(f"members &gt; row {short_uuid(ROW_B)} &gt; name", "Rui", "Rui Costa") in html


def test_separated_row_lists_its_own_details(admin_client):
    sub = _submission(fields={"members": [{"uuid": ROW_A, "name": "Ana"}]})
    row = SeparatedSubmission.objects.get(submission=sub, repeater_key="members")
    SeparatedSubmission.objects.filter(pk=row.pk).update(repeater_rank="zz")
    html = _changed(admin_client, _last(SeparatedSubmissionEvent, row))
    assert _cells("Repeater rank", str(row.repeater_rank), "zz") in html


def test_insert_and_delete_list_the_answers(admin_client):
    sub = _submission()
    inserted = _last(SubmissionEvent, sub)
    sub.delete()
    deleted = SubmissionEvent.objects.get(pgh_label="delete")
    for event, text in ((inserted, "Created with these answers"), (deleted, "Deleted. Its last answers were")):
        html = _changed(admin_client, event)
        assert text in html
        assert _cells("village", "Dili") in html


def test_update_with_nothing_to_compare_or_nothing_different(admin_client):
    sub = _submission()
    Submission.objects.filter(pk=sub.pk).update(created="2020-01-01T00:00:00Z")
    event = _last(SubmissionEvent, sub)
    assert event.pgh_label == "update"
    assert "No difference from the event before in the answers, or in: status, owner, form type, is active." in _changed(admin_client, event)
    SubmissionEvent.objects.filter(pgh_id__lt=event.pgh_id).delete()
    assert "No earlier event" in _changed(admin_client, event)


def test_answers_are_escaped(admin_client):
    attack = "<script>alert(1)</script>"
    sub = _submission(fields={attack: attack})
    inserted = _last(SubmissionEvent, sub)
    sub.fields = {attack: attack + "2"}
    sub.save()
    for event in (inserted, _last(SubmissionEvent, sub)):
        page = admin_client.get(_url(SubmissionEvent, "change", event.pk)).content.decode()
        assert attack not in page
        assert "&lt;script&gt;alert(1)" in page


def test_an_owner_deleted_since_is_still_named(admin_client):
    user = get_user_model().objects.create_user("gone")
    sub = _submission(user=user)
    event, user_id = _last(SubmissionEvent, sub), user.pk
    user.delete()
    expected = f"user {user_id} (deleted)"
    assert expected in admin_client.get(_url(SubmissionEvent, "changelist")).content.decode()
    page = admin_client.get(_url(SubmissionEvent, "change", event.pk))
    assert expected in page.content.decode()


@pytest.mark.parametrize("model", ALL_EVENTS)
def test_list_queries_do_not_grow_and_leave_out_the_answers(admin_client, model):
    def queries() -> list[str]:
        with CaptureQueriesContext(
            connection,
        ) as captured:
            _listed(admin_client, model)
        return [q["sql"] for q in captured]

    def _selected(sql: str) -> str:
        # Reading one key out of the event is the database's work; selecting the column loads it all.
        return sql.replace(f'("{model._meta.db_table}"."event" #>> ', "")

    def owned(n: int) -> None:
        _submission(user=get_user_model().objects.create_user(f"owner{n}"))

    owned(0)
    queries()  # the first request also fills caches
    few = queries()
    for n in range(1, 6):
        owned(n)
    many = queries()
    assert len(many) == len(few)
    assert len([sql for sql in many if "COUNT(" in sql]) == 1
    answers = "event" if model is SubmissionEventRecord else "fields"
    assert not [sql for sql in many if f'"{model._meta.db_table}"."{answers}"' in _selected(sql)]


@pytest.mark.parametrize("model", ALL_EVENTS)
def test_events_cannot_be_added_changed_or_deleted(admin_client, model):
    _submission()
    event = model.objects.first()
    assert admin_client.get(_url(model, "add")).status_code == 403
    assert admin_client.post(_url(model, "change", event.pk), {"form_type": "x"}).status_code == 403
    assert admin_client.post(_url(model, "delete", event.pk), {"post": "yes"}).status_code == 403


def test_record_list_says_what_happened_to_which_submission_and_who_by(admin_client):
    sub = _submission()
    with context(actor="ana@example.org"):
        sub.status = Submission.Status.VERIFIED
        sub.save()
    newest, oldest = _listed(admin_client, SubmissionEventRecord)
    assert (newest.type, oldest.type) == ("submission:status", "submission:create")
    html = admin_client.get(_url(SubmissionEventRecord, "changelist")).content.decode()
    for text in ("submission:status", short_uuid(sub.key), "Household", 'field-actor">ana@example.org<', 'field-actor">-<'):
        assert text in html


def test_searching_records_by_submission_or_event(admin_client):
    sub, _other = _submission(), _submission()
    (record,) = _records(sub)
    for term in (str(sub.key), short_uuid(sub.key), str(record.event_id)):
        assert _listed(admin_client, SubmissionEventRecord, q=term) == [record]


def test_record_shows_answers_and_details_before_and_after(admin_client, admin_user):
    sub = _submission(fields={"village": "Dili", "same": "kept", "members": [{"uuid": ROW_A, "name": "Ana"}]})
    sub.fields = {"village": "Baucau", "same": "kept", "members": [{"uuid": ROW_A, "name": "Eva"}]}
    sub.user = admin_user
    sub.status = Submission.Status.VERIFIED
    sub.is_active = False
    sub.save()
    pages = {r.type: _changed(admin_client, r) for r in _records(sub)}
    assert "Created with these answers" in pages["submission:create"] and _cells("village", "Dili") in pages["submission:create"]
    edit = pages["submission:edit"]
    assert _cells("village", "Dili", "Baucau") in edit
    assert _cells(f"members &gt; row {short_uuid(ROW_A)} &gt; name", "Ana", "Eva") in edit
    assert _cells("Owner", "-", "admin") in edit
    assert "same" not in edit and "Status" not in edit
    assert _cells("Status", "New Submission", "Verified") in pages["submission:status"]
    assert _cells("Is active", "True", "False") in pages["submission:remove"]


def test_record_names_an_owner_deleted_since(admin_client):
    user = get_user_model().objects.create_user("gone")
    sub = _submission(user=user)
    user_id = user.pk
    sub.user = None
    sub.save()
    user.delete()
    assert _cells("Owner", f"user {user_id} (deleted)", "-") in _changed(admin_client, _records(sub)[-1])


def test_record_of_a_delete_lists_the_last_answers(admin_client):
    sub = _submission()
    key = sub.key
    sub.delete()
    html = _changed(admin_client, SubmissionEventRecord.objects.get(submission=key, type="submission:delete"))
    assert "Deleted. Its last recorded answers were" in html and _cells("village", "Dili") in html


def test_record_whose_earlier_history_is_missing_still_opens(admin_client, admin_user):
    """A submission older than the recording of events has a history that starts with an edit."""
    (sub,) = Submission.objects.bulk_create([Submission(form_type="Household", fields={"village": "Dili", "old": "x", "members": [{"uuid": ROW_A, "name": "Ana"}]})])
    sub.fields = {"village": "Baucau", "members": [{"uuid": ROW_A, "name": "<b>Eva</b>"}]}
    sub.status = Submission.Status.VERIFIED
    sub.save()
    edit, status = _records(sub)
    html = _changed(admin_client, edit)
    assert "earlier values are not known" in html
    assert _cells("village", "Baucau") in html and _cells("old", "(cleared)") in html
    assert "members (row changes)" in html and "&lt;b&gt;Eva" in html and "<b>" not in html
    moved = _changed(admin_client, status)
    assert _cells("Status before", "New Submission") in moved and _cells("Status", "Verified") in moved
    sub.user = admin_user
    sub.save()
    assert _cells("Owner", "admin") in _changed(admin_client, _records(sub)[-1])

    record_reset(sub)
    assert "First recorded with these answers" not in _changed(admin_client, _records(sub)[-1])
    sub.fields = {"village": "Same", "members": sub.fields["members"]}
    sub.save()
    # Known again after a reset.
    assert _cells("village", "Baucau", "Same") in _changed(admin_client, _records(sub)[-1])


def test_record_of_a_first_reset_lists_the_answers(admin_client):
    (sub,) = Submission.objects.bulk_create([Submission(form_type="Household", fields={"village": "Dili"})])
    record_reset(sub)
    html = _changed(admin_client, _records(sub)[0])
    assert "First recorded with these answers" in html and _cells("village", "Dili") in html


def test_records_sort_only_by_time(admin_client):
    """Sorting by another column reads every event in the table to find its actor."""
    _submission()
    headers = admin_client.get(_url(SubmissionEventRecord, "changelist")).content.decode().split("<thead>")[1].split("</thead>")[0]
    assert headers.count("sortable") == 1 and "column-time" in headers


def test_a_row_moved_is_labelled_as_an_order(admin_client):
    rows = [{"uuid": ROW_A, "name": "Ana"}, {"uuid": ROW_B, "name": "Rui"}]
    sub = _submission(fields={"members": rows})
    sub.fields = {"members": rows[::-1]}
    sub.save()
    for event in (_last(SubmissionEvent, sub), _records(sub)[-1]):
        assert "members (row order)" in _changed(admin_client, event)


def test_answers_that_are_not_an_object_still_open(admin_client):
    sub = _submission()
    SeparatedSubmission.objects.filter(submission=sub).update(fields=["a", "list"])
    html = _changed(admin_client, SeparatedSubmissionEvent.objects.latest("pgh_id"))
    assert ">answers<" in html and "Dili" in html and "list" in html


def test_recorded_context_is_shown(admin_client):
    sub = _submission()
    with pghistory.context(page="/verify/"), context(reason="checked by phone"):
        sub.status = Submission.Status.VERIFIED
        sub.save()
    for event, text in ((_last(SubmissionEvent, sub), "/verify/"), (_records(sub)[-1], "checked by phone")):
        response = admin_client.get(_url(type(event), "change", event.pk))
        assert text in _admin_of(response).recorded_context(event)


def test_times_are_in_the_current_timezone(admin_client):
    _submission()
    SubmissionEvent.objects.update(pgh_created_at="2026-12-24T07:21:56Z")
    with timezone.override("Asia/Dili"):
        assert "2026-12-24 16:21:56" in admin_client.get(_url(SubmissionEvent, "changelist")).content.decode()


def test_record_of_a_submission_created_again_after_a_delete(admin_client):
    sub = _submission()
    key = sub.key
    sub.delete()
    again = _submission(key=key, fields={"village": "Baucau"})
    html = _changed(admin_client, _records(again)[-1])
    assert "Created with these answers" in html and _cells("village", "Baucau") in html


@pytest.mark.parametrize(
    ("unrecorded", "then", "shown"),
    [
        ({"status": 3}, {"status": 1}, [("Status before", "Verified"), ("Status", "New Submission")]),
        ({"status": 3}, {"status": 2}, [("Status before", "Verified"), ("Status", "Rejected")]),
        ({"fields": {"village": "Baucau"}}, {"fields": {"village": "Dili"}}, [("village", "Dili")]),
        ({"fields": {"village": "Dili", "extra": 1}}, {"fields": {"village": "Dili"}}, [("extra", "(cleared)")]),
        ({"form_type": "School"}, {"status": 3}, [("Status before", "New Submission"), ("Status", "Verified")]),
    ],
)
def test_record_never_contradicts_its_event_after_an_unrecorded_write(admin_client, unrecorded, then, shown):
    """A bulk update records no event, so the events before the next save can disagree with it."""
    sub = _submission()
    Submission.objects.filter(pk=sub.pk).update(**unrecorded)
    sub.refresh_from_db()
    for name, value in then.items():
        setattr(sub, name, value)
    sub.save()
    html = _changed(admin_client, _records(sub)[-1])
    assert "earlier values are not known" in html
    for cells in shown:
        assert _cells(*cells) in html


def test_a_complete_history_is_never_called_incomplete(admin_client, admin_user):
    """Removed answers are listed in the stored order, which replaying the events does not keep."""
    row = {"uuid": ROW_A, "zz": 1, "a": 2, "long_name": 3}
    sub = _submission(fields={"zz": 1, "village": 1.5, "members": [row]})
    for change in (
        {"fields": {"zz": 1, "village": 1.5, "a": 1, "bbb": 2, "members": [row]}},
        {"fields": {"members": [{"uuid": ROW_A, "x": 1}]}},
        {"fields": {}, "user": admin_user, "form_type": "School", "status": 3, "is_active": False},
        {"is_active": True},
    ):
        for name, value in change.items():
            setattr(sub, name, value)
        sub.save()
    records = _records(sub)
    assert {r.type.split(":")[1] for r in records} == {"create", "edit", "status", "remove", "restore"}
    for record in records:
        assert "not known" not in _changed(admin_client, record)


def test_record_of_a_reset_shows_what_the_events_had_missed(admin_client):
    sub = _submission()
    Submission.objects.filter(pk=sub.pk).update(fields={"village": "Baucau"})
    record_reset(sub)
    record_reset(sub)
    missed, repeated = _records(sub)[1:]
    assert _cells("village", "Dili", "Baucau") in _changed(admin_client, missed)
    assert "No difference from the event before" in _changed(admin_client, repeated)


def test_record_with_missing_history_says_what_little_it_knows(admin_client):
    (sub,) = Submission.objects.bulk_create([Submission(form_type="Household", fields={"village": "Dili"})])
    key = sub.key
    for name, value in (("form_type", "School"), ("is_active", False), ("is_active", True)):
        setattr(sub, name, value)
        sub.save()
    sub.delete()
    edit, remove, restore, delete = (_changed(admin_client, r) for r in SubmissionEventRecord.objects.filter(submission=key).order_by("pk"))
    assert _cells("Form type", "School") in edit
    assert _cells("Is active", "False") in remove
    assert _cells("Is active", "True") in restore
    assert "earlier values are not known" in delete and "<table>" not in delete


def test_an_owner_hidden_by_the_default_manager_is_not_called_deleted(admin_client, admin_user, monkeypatch):
    """A project's user model may hide inactive users from its default manager."""
    sub = _submission()
    sub.user = admin_user
    sub.save()
    record = _records(sub)[-1]
    monkeypatch.setattr(type(get_user_model().objects), "get_queryset", lambda self: QuerySet(self.model).none() if self.name == "objects" else QuerySet(self.model))
    model_admin = admin.site._registry[SubmissionEventRecord]
    assert _cells("Owner", "-", "admin") in model_admin.what_changed(record)  # type: ignore[attr-defined]
