from io import StringIO

import yaml
from django.core.management import call_command


def test_openapi_schema_generates_without_warnings():
    out = StringIO()
    call_command("spectacular", "--validate", "--fail-on-warn", stdout=out)

    schema = yaml.safe_load(out.getvalue())
    assert "/api/v1/health/" in schema["paths"]
