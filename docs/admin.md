# Administration Tutorial

The FormKit "admin" page has a number of changes to help adding new components, including support for JSON and translated fields.

In this tutorial, we will
 - Create a simple FormKit date note
 - Verify that we can serialize it and retrieve it through the API

## Adding a New Formkit Node

Most forms are defined as "FormKit" nodes.

To add a simple 'date' node:

 - Open the "admin/" page to [http://localhost:8000/admin/formkit_ninja/formkitschemanode/](http://localhost:8000/admin/formkit_ninja/formkitschemanode/) (change the server URL if required)
 - Click "Add Form Kit Schema Node"

You'll see a small form with the initial "node type" and "description" fields.

### Setting the Node Type

Most of the data we pass to the frontend is 'FormKit nodes'. It's also possible to add "components" and "elements". First choose "FormKit" as the node type.

Enter the following:

| FIeld | value |
|---|---|
|Node type | "Formkit" |
|Description | "This is my Date Node" |

Click "Save and Continue Editing"

### Add Additional Options

Now you should see additional options

| Field | Value|
|---|---|
| Formkit | date |
|Name | "date" |

Now if you check the database, you ought to have the `FormKitSchemaNode` in the database

```
>>> FormKitSchemaNode
<class 'formkit_ninja.models.FormKitSchemaNode'>
>>> FormKitSchemaNode.objects.first()
<FormKitSchemaNode: FormKitSchemaNode object (b0fc2155-8bb1-419c-b628-0dc994226403)>
>>> FormKitSchemaNode.objects.first().node
{'formkit': 'date', 'description': 'Date', 'name': 'date'}
>>> FormKitSchemaNode.objects.first().label
{'tet': 'data', 'en': 'date'}
>>> FormKitSchemaNode.objects.first().id
UUID('b0fc2155-8bb1-419c-b628-0dc994226403')
```

### Processing Your Node

This can be transformed into a Pydantic object 

```
>>> FormKitSchemaNode.objects.first().get_node()
DateNode(children=None, key=None, if_condition=None, for_loop=None, bind=None, meta=None, id=None, name='date', label=None, help=None, validation=None, validationLabel=None, validationVisibility=None, validationMessages=None, placeholder=None, value=None, prefixIcon=None, icon=None, title=None, code_scheme=None, classes=None, readonly=None, sectionsSchema=None, django_field_type='DateField', django_field_args={}, django_field_positional_args=[], pydantic_field_type='date', extra_imports=[], validators=[], list_filter=None, additional_props={'description': 'Date'}, node_type='formkit', formkit='date')
```

And a valid JSON object

```
>>> FormKitSchemaNode.objects.first().get_node().model_dump_json(exclude_none=True)
'{"name":"date","formkit":"date","description":"Date"}'
```

### Check The API

My node has a UUID of `b0fc2155-8bb1-419c-b628-0dc994226403`

I can check that I can fetch it from the API at

`http://localhost:8002/api/formkit/node/b0fc2155-8bb1-419c-b628-0dc994226403`

## Seeing What Happened to a Submission

Three pages list what happened, newest first:

 - **Submission event records**: the events the library records on each save and delete, if your application keeps them in the library's own table (the default).
 - **Submission events**: every time a submission's row was created (`insert`), changed (`update`) or deleted (`delete`) in the database.
 - **Separated submission events**: the same, for the rows a submission is split into.

On each of them:

 - Click the submission's short key in a row, or search for the key or its first 8 characters, to see only that submission's events. This works after the submission is deleted.
 - Click the time to open an event. "What changed" lists each answer and detail that differs from before, with its old and new value. Event records work out the old values from the events before. If those are missing, as for a submission older than event recording, or contradict this one, because a write such as a bulk update recorded none, the page shows only what the event itself recorded and says so; some such writes leave no trace, and then an old value can be wrong.
 - "Owner" is the submission's user, who may not be the person who made the change. Event records show that person under "By" if your application records the change inside `context(actor=...)`. The other two show them under "Recorded context" if it uses pghistory's middleware.
