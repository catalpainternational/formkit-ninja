import warnings

from django.core.management.base import BaseCommand

from formkit_ninja import formkit_schema, models
from formkit_ninja.schemas import Schemas
from formkit_ninja.services.schema_import import SchemaImportService


class Command(BaseCommand):
    help = "Replace every form in the database with the bundled sample schemas (pass --delete-everything)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--delete-everything",
            action="store_true",
            help="Confirm that every node, option, option group and schema in the database is deleted first",
        )

    def handle(self, *args, delete_everything=False, **options):
        if not delete_everything:
            message = (
                "import_forms deletes every node, option, option group and schema before it loads the samples. "
                "Pass --delete-everything to say that is what you want; a later major release will refuse to run "
                "without it. To load one form without touching the others, use load_node_tree."
            )
            # Python hides a DeprecationWarning raised outside __main__, so the person running
            # the command is told on stderr as well.
            self.stderr.write(self.style.WARNING(message))
            warnings.warn(message, DeprecationWarning, stacklevel=2)
        models.FormComponents.objects.all().delete()
        models.FormKitSchema.objects.all().delete()
        models.FormKitSchemaNode.objects.all().delete()
        models.Option.objects.all().delete()
        models.OptionGroup.objects.all().delete()

        schemas = Schemas()
        for schema_name in schemas.list_schemas():
            # Each part of the form becomes a 'Schema'
            schema = schemas.as_json(schema_name)
            pydantic_schema = formkit_schema.FormKitSchema.parse_obj([schema])
            SchemaImportService.import_schema(pydantic_schema, label=schema_name)
