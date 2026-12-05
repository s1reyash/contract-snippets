import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CommandTests(unittest.TestCase):
    def run_command(self, document, spec="examples/openapi.json"):
        return subprocess.run(
            [sys.executable, str(ROOT / "contract_snippets.py"), "--spec", str(spec), str(document)],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=10)

    def run_markdown(self, markdown, spec=None):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            file = root / "test.md"
            file.write_text(markdown, encoding="utf-8")
            if spec is None:
                return self.run_command(file)
            spec_file = root / "spec.json"
            spec_file.write_text(json.dumps(spec), encoding="utf-8")
            return self.run_command(file, spec_file)

    def test_request_ref_and_inline_response(self):
        result = self.run_command("examples/orders.md")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Checked 2", result.stdout)

    def test_stale_field(self):
        result = self.run_command("examples/stale.md")
        self.assertEqual(result.returncode, 1)
        self.assertIn("examples/stale.md:3: /quantity", result.stderr)

    def test_missing_operation(self):
        result = self.run_markdown("~~~json contract DELETE /missing 200\n{}\n~~~\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No inline", result.stderr)

    def test_no_annotation(self):
        self.assertEqual(self.run_markdown("~~~json\n{}\n~~~\n").returncode, 2)

    def test_non_json_constant(self):
        result = self.run_markdown("~~~json contract POST /orders request\nNaN\n~~~\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Non-JSON constant", result.stderr)

    def test_remote_ref_is_rejected(self):
        spec = json.loads((ROOT / "examples/openapi.json").read_text())
        spec["components"]["schemas"]["NewOrder"] = {"$ref": "https://example.invalid/schema.json"}
        result = self.run_markdown("~~~json contract POST /orders request\n{}\n~~~\n", spec)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Only local", result.stderr)

    def test_open_fence_fails(self):
        result = self.run_markdown("~~~json contract POST /orders request\n{}\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unclosed", result.stderr)

    def test_json_pointer_escaping_reports_escaped_path_and_passes_valid(self):
        spec = {
            "openapi": "3.1.0",
            "paths": {
                "/items": {
                    "get": {
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "required": ["a/b~c"],
                                            "properties": {
                                                "a/b~c": {"type": "integer"},
                                            },
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            },
        }
        failing = self.run_markdown(
            '~~~json contract GET /items 200\n{"a/b~c": "wrong"}\n~~~\n',
            spec,
        )
        self.assertEqual(failing.returncode, 1)
        self.assertIn("test.md:1: /a~1b~0c", failing.stderr)

        passing = self.run_markdown(
            '~~~json contract GET /items 200\n{"a/b~c": 42}\n~~~\n',
            spec,
        )
        self.assertEqual(passing.returncode, 0, passing.stderr)
        self.assertIn("Checked 1", passing.stdout)
