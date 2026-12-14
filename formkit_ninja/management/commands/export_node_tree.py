from pathlib import Path

from django.core.management.base import BaseCommand

from formkit_ninja.services.node_tree_file import node_tree_json


class Command(BaseCommand):
    help = "Write one form's node tree as a sorted JSON file (to stdout, or to --output)"

    def add_arguments(self, parser):
        parser.add_argument("root", help="The id of the form's top node")
        parser.add_argument("--output", "-o", type=Path, help="File to write; stdout when left out")

    def handle(self, *args, root, output=None, **options):
        text = node_tree_json(root)
        if output is None:
            self.stdout.write(text, ending="")
        else:
            output.write_text(text, encoding="utf-8")
