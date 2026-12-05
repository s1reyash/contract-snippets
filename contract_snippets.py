"""Offline validation for explicitly marked Markdown JSON examples."""
import argparse
import json
from pathlib import Path
import re
import sys

from jsonschema import Draft202012Validator, SchemaError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from referencing.exceptions import Unresolvable

FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}
SCHEMA_MAPS = ("properties", "patternProperties", "dependentSchemas", "$defs")
SCHEMA_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems")
SUBSCHEMAS = ("not", "if", "then", "else", "items", "contains", "propertyNames",
              "additionalProperties", "unevaluatedProperties", "unevaluatedItems")


def reject_constant(value):
    raise ValueError(f"Non-JSON constant: {value}")


def load_json(value):
    return json.loads(value, parse_constant=reject_constant)


def examples(text):
    marker, annotation, body, start = None, None, [], 0
    for line_no, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if marker is None:
            if match:
                marker, info = match.groups()
                info = info.split()
                annotation = info[2:] if info[:2] == ["json", "contract"] else None
                start, body = line_no, []
        elif match and match[1][0] == marker[0] and len(match[1]) >= len(marker) and not match[2].strip():
            if annotation is not None:
                yield start, annotation, "\n".join(body), True
            marker, annotation = None, None
        elif annotation is not None:
            body.append(line)
    if annotation is not None:
        yield start, annotation, "", False


def escape(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def pointer(parts):
    return "/" + "/".join(map(escape, parts)) if parts else ""


def inspect_schema(schema):
    if not isinstance(schema, dict):
        return
    if any(k in schema for k in ("$id", "$schema", "$dynamicRef", "$recursiveRef")):
        raise ValueError("Custom schema dialects, identifiers, and dynamic references are not supported")
    if "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/components/schemas/"):
            raise ValueError("Only local #/components/schemas/ references are supported")
    for key in SCHEMA_MAPS:
        value = schema.get(key)
        if isinstance(value, dict):
            for child in value.values():
                inspect_schema(child)
    for key in SCHEMA_LISTS:
        value = schema.get(key)
        if isinstance(value, list):
            for child in value:
                inspect_schema(child)
    for key in SUBSCHEMAS:
        inspect_schema(schema.get(key))


def validator_for(spec, annotation):
    if len(annotation) != 3:
        raise ValueError("Expected: json contract METHOD /path request|STATUS")
    method, route, example_kind = annotation
    if method not in METHODS or not route.startswith("/"):
        raise ValueError("Use an uppercase HTTP method and exact OpenAPI path")
    if example_kind != "request" and not re.fullmatch(r"[1-5][0-9]{2}", example_kind):
        raise ValueError("Use request or an exact HTTP status such as 201")
    keys = ["paths", route, method.lower()]
    keys += ["requestBody"] if example_kind == "request" else ["responses", example_kind]
    keys += ["content", "application/json", "schema"]
    schema = spec
    for index, key in enumerate(keys):
        if not isinstance(schema, dict) or key not in schema:
            raise ValueError(f"No inline application/json contract at {pointer(keys[:index + 1])}")
        schema = schema[key]
    components = spec.get("components", {}).get("schemas", {})
    if not isinstance(components, dict):
        raise ValueError("components.schemas must be an object")
    for node in [schema, *components.values()]:
        Draft202012Validator.check_schema(node)
        inspect_schema(node)
    # Use a synthetic origin and an offline registry. No fetch callback is installed.
    uri = "urn:contract-snippets:openapi"
    registry = Registry().with_resource(uri, Resource.from_contents(spec, default_specification=DRAFT202012))
    from urllib.parse import quote
    return Draft202012Validator({"$ref": uri + "#" + quote(pointer(keys), safe="/~")}, registry=registry)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path, help="OpenAPI 3.1 document (JSON)")
    parser.add_argument("markdown", type=Path, nargs="+", help="Markdown files to check")
    args = parser.parse_args(argv)
    try:
        spec = load_json(args.spec.read_text(encoding="utf-8"))
        if (not isinstance(spec, dict) or not re.fullmatch(r"3\.1\.[0-9]+", str(spec.get("openapi", "")))
                or not isinstance(spec.get("paths"), dict)):
            raise ValueError("Expected an OpenAPI 3.1 JSON document with paths")
        if spec.get("jsonSchemaDialect") not in (None, "https://json-schema.org/draft/2020-12/schema",
                                                  "https://spec.openapis.org/oas/3.1/dialect/base"):
            raise ValueError("Custom JSON Schema dialects are not supported")
    except (OSError, ValueError) as error:
        print(f"{args.spec}: {error}", file=sys.stderr)
        return 2
    total, invalid, setup_errors = 0, 0, 0
    for file in args.markdown:
        try:
            source = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            print(f"{file}: {error}", file=sys.stderr)
            setup_errors += 1
            continue
        for line, annotation, body, closed in examples(source):
            total += 1
            where = f"{file}:{line}"
            try:
                if not closed:
                    raise ValueError("Unclosed JSON contract fence")
                instance = load_json(body)
                validator = validator_for(spec, annotation)
                errors = list(validator.iter_errors(instance))
                for error in errors:
                    print(f"{where}: {pointer(error.absolute_path) or '(root)'}: {error.message}", file=sys.stderr)
                invalid += bool(errors)
            except (SchemaError, ValueError, TypeError, AttributeError, Unresolvable, RecursionError) as error:
                print(f"{where}: {error}", file=sys.stderr)
                invalid += 1
    if not total:
        print("No marked JSON contract examples found.", file=sys.stderr)
    print(f"Checked {total} marked example(s); {invalid} invalid.")
    return 2 if setup_errors or not total else int(invalid > 0)


if __name__ == "__main__":
    sys.exit(main())
