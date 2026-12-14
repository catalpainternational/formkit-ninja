"""One form's node tree as a file: a stable export, and a loader that only touches that tree.

A consumer keeps a copy of each form's design in its repository, exported from the database
that owns it. The export is sorted and leaves out what changes on every save (timestamps, who
saved, the change counter), so exporting the same design twice gives the same bytes and a
diff shows only real edits.

The loader writes the file back as it is: each node by its id, inserted or updated, and each
parent's list of children set to what the file says. Nodes and links outside the file are left
alone, unlike ``import_forms``, which deletes every node first. Rows are written the way
``loaddata`` writes them, without ``FormKitSchemaNode.save()``, so what is loaded is exactly
what was exported.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction

from formkit_ninja.models import FormKitSchemaNode, NodeChildren

#: Columns that change on every save, or point at users another database will not have.
#: They are left out of the file. A load keeps the database's values, except ``track_change``,
#: which the database moves forward whenever a node is written.
LEFT_OUT = ("created", "updated", "created_by", "updated_by", "track_change")

NODE_MODEL = "formkit_ninja.formkitschemanode"


def tree_node_ids(root_id: uuid.UUID | str) -> list[uuid.UUID]:
    """The root and every node linked under it, each once."""
    root = uuid.UUID(str(root_id))
    if not FormKitSchemaNode.objects.filter(pk=root).exists():
        raise FormKitSchemaNode.DoesNotExist(f"no node {root}")
    seen = {root}
    todo = [root]
    while todo:
        children = NodeChildren.objects.filter(parent_id__in=todo).values_list("child_id", flat=True)
        todo = [child for child in children if child not in seen]
        seen.update(todo)
    return sorted(seen, key=str)


def child_ids(parent_id: uuid.UUID | str) -> list[uuid.UUID]:
    """A node's children in their order."""
    links = NodeChildren.objects.filter(parent_id=uuid.UUID(str(parent_id))).order_by("order", "child_id")
    return list(links.values_list("child_id", flat=True))


def export_node_tree(root_id: uuid.UUID | str) -> dict[str, Any]:
    """The node tree under ``root_id`` as plain data, sorted so the same design gives the same result."""
    ids = tree_node_ids(root_id)
    nodes = FormKitSchemaNode.objects.filter(pk__in=ids).order_by("pk")
    with_option_group = [str(node.pk) for node in nodes if node.option_group_id is not None]
    if with_option_group:
        raise ValueError(f"nodes with an option group cannot be exported yet: {', '.join(with_option_group)}")
    records = []
    for record in serializers.serialize("python", nodes):
        fields = {name: value for name, value in record["fields"].items() if name not in LEFT_OUT}
        records.append({"id": str(record["pk"]), **fields})
    children = {str(node_id): child_ids(node_id) for node_id in ids}
    children = {parent: kids for parent, kids in children.items() if kids}
    # Round-trip through JSON so the result holds only what the file will hold.
    return json.loads(json.dumps({"root": str(uuid.UUID(str(root_id))), "nodes": records, "children": children}, cls=DjangoJSONEncoder))


def node_tree_json(root_id: uuid.UUID | str) -> str:
    """The file's text: ``export_node_tree`` with sorted keys, two-space indents and a final newline."""
    return json.dumps(export_node_tree(root_id), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _same(loaded: models.Model, current: models.Model) -> bool:
    """Whether every column the file carries already holds the file's value.

    Compared as JSON text, because Python counts ``True == 1`` and ``1 == 1.0``: a file that
    turns a ``1`` into ``true`` changes the node and must be written.
    """
    fields = [f for f in FormKitSchemaNode._meta.concrete_fields if f.name not in LEFT_OUT and not f.primary_key]
    return all(_as_json(getattr(loaded, f.attname)) == _as_json(getattr(current, f.attname)) for f in fields)


def _as_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, cls=DjangoJSONEncoder)


@transaction.atomic
def load_node_tree(data: dict[str, Any]) -> int:
    """Write an exported tree into the database and return how many nodes it holds.

    Each node is inserted, or updated in place if its id exists and the file changes it; a node
    the file leaves as it is is not written, so devices are not sent it again and an unchanged
    protected node does not stop the load (a changed one does: the database refuses it). On an update the columns in ``LEFT_OUT`` keep their current values.
    Each node in the file gets exactly the children the file lists, in its order; a node not
    listed under ``children`` has none. No node is deleted.

    Rows are written the way ``loaddata`` writes them, without ``FormKitSchemaNode.save()`` and
    its checks, so the file must be an export, not hand-edited. It must also come from the same
    formkit-ninja version as the database: a column the file
    lacks is reset to its default, and one the model lacks is an error.
    """
    nodes = data["nodes"]
    records = [{"model": NODE_MODEL, "pk": node["id"], "fields": {k: v for k, v in node.items() if k != "id"}} for node in nodes]
    existing = FormKitSchemaNode.objects.in_bulk([node["id"] for node in nodes])
    for loaded in serializers.deserialize("python", records):
        current = existing.get(loaded.object.pk)
        if current is not None:
            if _same(loaded.object, current):
                continue
            for name in LEFT_OUT:
                setattr(loaded.object, name, getattr(current, name))
        loaded.save()

    for node in nodes:
        wanted = data["children"].get(node["id"], [])
        if [str(child) for child in child_ids(node["id"])] != wanted:
            # The order column is kept by database triggers: an insert always goes to the end.
            # So a changed list is written again from the start, in the file's order.
            NodeChildren.objects.filter(parent_id=node["id"]).delete()
            for child in wanted:
                NodeChildren.objects.create(parent_id=node["id"], child_id=child)
    return len(nodes)
