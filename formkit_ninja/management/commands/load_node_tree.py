import json
from pathlib import Path

from django.core.management.base import BaseCommand

from formkit_ninja.services.node_tree_file import load_node_tree


class Command(BaseCommand):
    help = "Load node tree files written by export_node_tree; nodes outside the files are left alone"

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="+", type=Path)

    def handle(self, *args, files, **options):
        for path in files:
            count = load_node_tree(json.loads(path.read_text(encoding="utf-8")))
            self.stdout.write(f"{path}: {count} nodes")
