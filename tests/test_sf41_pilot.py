"""The SF_4_1 pilot: a live form described by its structured fields alone (#124).

SF_4_1 is the smallest live form with conditions: six fields, two of which show
once the field before them is answered. ``AS_STORED`` is how its fields are
stored today, with FormKit strings beside the structured fields. ``restated()``
gives the same form with the two conditions stored as data and every FormKit
string the fields already describe removed.

These tests pin two things. The FormKit output of the restated form is what
FormKit gets today, so restating the live form changes nothing for FormKit
users. And the structured read of the restated form is the fixture the
TanStack Form (Vue) renderer in ``renderers/tanstack-vue`` is tested against;
run with ``UPDATE_FIXTURES=1`` to rewrite it after a deliberate change.
"""

import copy
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from formkit_ninja import models
from formkit_ninja.form_read import schema_form
from formkit_ninja.models import FormComponents, NodeChildren
from formkit_ninja.structured_schema import structured_form

FIXTURE = Path(__file__).parent.parent / "renderers" / "tanstack-vue" / "fixtures" / "SF_4_1.structured.json"

REQUIRED = {"validation": "required"}

# The datepicker draws a dot on today's date; FormKit-only presentation, kept as stored.
TODAY_HIGHLIGHT = {
    "day": {
        "children": [
            "$day.getDate()",
            {
                "children": [
                    {
                        "children": [{"$el": "div", "attrs": {"class": "formkit-day-highlight"}, "if": "$attrs._currentDate().year === $day.getFullYear()"}],
                        "if": "$attrs._currentDate().month === $day.getMonth()",
                    }
                ],
                "if": "$attrs._currentDate().day === $day.getDate()",
            },
        ]
    }
}

# Copied from Partisipa's stored SF_4_1 (measured: its reference data on 2026-12-16).
# Each entry: key, node JSON, and the model columns that are set.
AS_STORED = [
    (
        "cb504138-8a73-4146-a20d-6336272168c3",
        {
            "$formkit": "datepicker",
            "additional_props": {"validation": "required", "valueFormat": "YYYY-MM-DD"},
            "calendarIcon": "calendar",
            "format": "DD/MM/YYYY",
            "id": "date",
            "key": "date",
            "label": '$gettext("Date")',
            "name": "date",
            "nextIcon": "angleRight",
            "prevIcon": "angleLeft",
            "validation": "required",
            "valueFormat": "YYYY-MM-DD",
        },
        {"additional_props": {"_currentDate": "$getCurrentDate"}, "text_keys": {"label": {"key": "Date"}}, "sections_schema": TODAY_HIGHLIGHT},
    ),
    (
        "8f894d55-915a-4def-8b43-8c713d982481",
        {
            "$formkit": "select",
            "additional_props": REQUIRED,
            "id": "district",
            "key": "district",
            "label": "$gettext(Municipality)",
            "name": "district",
            "options": "$getLocations()",
            "validation": "required",
        },
        {"option_source": {"ancestors": [], "kind": "locations"}, "text_keys": {"label": {"key": "Municipality"}}},
    ),
    (
        "1c479656-151c-49ec-ac06-29f9c04b4859",
        {
            "$formkit": "select",
            "additional_props": REQUIRED,
            "id": "administrative_post",
            "if": "$get(district).value",
            "key": "administrative_post",
            "label": '$gettext("Administrative Post")',
            "name": "administrative_post",
            "options": "$getLocations($get(district).value)",
            "validation": "required",
        },
        {
            "option_source": {"ancestors": [{"field": "district", "per_index": False}], "kind": "locations"},
            "text_keys": {"label": {"key": "Administrative Post"}},
        },
    ),
    (
        "eb5fc0ee-6edf-4866-a266-778d4420c308",
        {
            "$formkit": "select",
            "additional_props": REQUIRED,
            "id": "suco",
            "if": "$get(administrative_post).value",
            "key": "suco",
            "label": "$gettext(Suco)",
            "name": "suco",
            "options": "$getLocations($get(district).value, $get(administrative_post).value)",
            "validation": "required",
        },
        {
            "option_source": {
                "ancestors": [{"field": "district", "per_index": False}, {"field": "administrative_post", "per_index": False}],
                "kind": "locations",
            },
            "text_keys": {"label": {"key": "Suco"}},
        },
    ),
    (
        "a7e37268-d2eb-4197-a7e0-7a75af7aec43",
        {
            "$formkit": "select",
            "additional_props": REQUIRED,
            "id": "activity",
            "key": "activity",
            "label": '$gettext("Activity name")',
            "name": "activity",
            "options": "$ida(cycle, 'current')",
            "placeholder": '$gettext("Please select")',
            "validation": "required",
        },
        {
            "option_source": {"arg": "current", "kind": "ida", "set": "cycle"},
            "text_keys": {"label": {"key": "Activity name"}, "placeholder": {"key": "Please select"}},
        },
    ),
    (
        "82dbff1e-4ce4-4b58-8336-1f41e43ee420",
        {
            "$formkit": "dropdown",
            "additional_props": REQUIRED,
            "key": "meeting_objective",
            "label": '$gettext("Meeting objective")',
            "name": "meeting_objective",
            "options": '$ida("meetingobjective")',
            "validation": "required",
        },
        {
            "additional_props": {"selectIcon": "angleDown"},
            "option_source": {"kind": "ida", "set": "meetingobjective"},
            "text_keys": {"label": {"key": "Meeting objective"}},
        },
    ),
]

# The two conditions, as data: each select shows once the one before it is answered.
CONDITIONS = {
    "administrative_post": [{"field": "district", "operator": "answered"}],
    "suco": [{"field": "administrative_post", "operator": "answered"}],
}
# Every FormKit string a structured field now describes.
DESCRIBED = ("if", "options", "label", "placeholder")


def restated() -> list[tuple[str, dict, dict]]:
    out = []
    for key, node, columns in copy.deepcopy(AS_STORED):
        for prop in DESCRIBED:
            node.pop(prop, None)
        if node["name"] in CONDITIONS:
            columns["visible_when"] = CONDITIONS[node["name"]]
        out.append((key, node, columns))
    return out


def build(fields: list[tuple[str, dict, dict]], keep_keys: bool = True) -> models.FormKitSchema:
    """Store the form; with ``keep_keys=False`` every row gets a new key, so two copies can coexist."""

    def key(value: str) -> UUID:
        return UUID(value) if keep_keys else uuid4()

    schema = models.FormKitSchema.objects.create(id=key("6d1c4a4e-0f41-4e43-9d1a-5f4f2b0c4141"), label="SF_4_1" if keep_keys else "SF_4_1 as stored")
    root = models.FormKitSchemaNode.objects.create(id=key("988dec37-c9fc-4053-bae7-d472a97ba72c"), label="SF_4_1", node_type="$formkit", node={"$formkit": "group", "name": "SF_4_1"})
    section = models.FormKitSchemaNode.objects.create(
        id=key("a597d968-6fa0-4e77-82c5-94380e7236dc"),
        label="meetinginformation",
        node_type="$formkit",
        node={"$formkit": "group", "id": "meetinginformation"},
        icon="las la-info-circle",
        title="Meeting information",
    )
    NodeChildren.objects.create(parent=root, child=section, order=1)
    for order, (node_key, node, columns) in enumerate(fields, start=1):
        field = models.FormKitSchemaNode.objects.create(id=key(node_key), node_type="$formkit", node=node, **columns)
        NodeChildren.objects.create(parent=section, child=field, order=order)
    FormComponents.objects.create(schema=schema, node=root, order=1)
    return schema


def formkit_fields(schema: models.FormKitSchema) -> list[dict]:
    (root,) = schema.nodes.all()
    (section,) = root.get_node_values()["children"]
    return section["children"]


@pytest.mark.django_db
class TestSF41Pilot:
    def test_formkit_gets_the_same_fields_from_the_restated_form(self):
        today = formkit_fields(build(AS_STORED, keep_keys=False))
        after = formkit_fields(build(restated()))

        # Two stored labels leave the text unquoted. FormKit 2.10 reads a bare word that names no
        # value as the word itself, so both spellings make the same call (measured: its `compile`).
        # The restated form quotes them, as the other four labels already are.
        assert [f["label"] for f in today if f["name"] in ("district", "suco")] == ["$gettext(Municipality)", "$gettext(Suco)"]
        assert [f["label"] for f in after if f["name"] in ("district", "suco")] == ['$gettext("Municipality")', '$gettext("Suco")']
        # The option list names its set without quotes, as the other live option lists already do
        # (`$ida(cycle, 'current')` above); the same bare-word rule makes it the same call.
        assert [f["options"] for f in today + after if f["name"] == "meeting_objective"] == ['$ida("meetingobjective")', "$ida(meetingobjective)"]
        for field in today + after:
            if field["name"] in ("district", "suco"):
                field.pop("label")
            if field["name"] == "meeting_objective":
                field.pop("options")
        assert after == today

    def test_the_restated_form_is_described_by_its_fields_alone(self):
        form = structured_form(schema_form(build(restated())))
        (root,) = form.nodes
        (section,) = root.children
        assert [f.props["name"] for f in section.children] == ["date", "district", "administrative_post", "suco", "activity", "meeting_objective"]
        assert all(f.literals == [] for f in section.children)
        assert all(prop not in f.props for f in section.children for prop in DESCRIBED)

    def test_the_renderer_fixture_is_the_structured_read(self):
        read = structured_form(schema_form(build(restated()))).model_dump(mode="json", exclude_none=True)
        text = json.dumps(read, indent=2, sort_keys=True) + "\n"
        if os.environ.get("UPDATE_FIXTURES"):
            FIXTURE.parent.mkdir(parents=True, exist_ok=True)
            FIXTURE.write_text(text)
        assert FIXTURE.read_text() == text, "run with UPDATE_FIXTURES=1 after a deliberate change"
