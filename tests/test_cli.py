from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from meetingintel_phone.cli import build_parser, main


class CliTests(unittest.TestCase):
    def test_commands_parse(self) -> None:
        parser = build_parser()
        self.assertEqual("fetch", parser.parse_args(["fetch", "--dry-run"]).command)
        self.assertEqual("status", parser.parse_args(["status"]).command)
        self.assertEqual("review", parser.parse_args(["review", "--dry-run"]).command)

    def _run_status(self, root: str, *flags: str) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--runtime-root", root, "status", *flags])
        return code, out.getvalue(), err.getvalue()

    def test_status_json_reports_only_counts_and_preserves_exit_codes(self) -> None:
        fields = ("pending_settlement", "settled_ready", "failed", "requires_operator_decision")
        cases = [
            (None, 0),
            ((), 0),
            (("settled_ready", "pending_settlement", "settled_ready", "unknown"), 0),
            (("failed",), 1),
            (("requires_operator_decision",), 1),
        ]
        for states, code in cases:
            with self.subTest(states=states), tempfile.TemporaryDirectory() as root:
                ledger = Path(root) / "fetch-ledger.json"
                if states is not None:
                    records = {
                        f"item-{i}": {"status": state, "relative_path": "synthetic.m4a"}
                        for i, state in enumerate(states)
                    }
                    ledger.write_text(json.dumps({"schema_version": 1, "records": records}))

                counts = {key: (states or ()).count(key) for key in fields}
                text = " ".join(f"{key}={value}" for key, value in counts.items())
                self.assertEqual((code, f"MI_PHONE_STATUS {text}\n", ""), self._run_status(root))
                self.assertEqual(
                    (code, json.dumps(counts, sort_keys=True) + "\n", ""),
                    self._run_status(root, "--json"),
                )
                self.assertEqual(states is not None, ledger.exists())

    def test_status_json_keeps_ledger_errors_on_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "fetch-ledger.json").write_text("{")
            expected = (2, "", "ERROR: ledger is unreadable or malformed\n")
            self.assertEqual(expected, self._run_status(root))
            self.assertEqual(expected, self._run_status(root, "--json"))

    def test_invalid_timezone_preserves_existing_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.json"
            original = '{"timezone":"UTC"}'
            config.write_text(original)
            for zone in ("Mars/Test", "/invalid"):
                with self.subTest(zone=zone):
                    result = main([
                        "--runtime-root", temporary, "configure",
                        "--remote", "demo:recordings", "--timezone", zone,
                        "--staging-root", "stage", "--canonical-root", "canonical",
                    ])
                    self.assertEqual(2, result)
                    self.assertEqual(original, config.read_text())

    def test_configure_is_local_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = main(
                [
                    "--runtime-root",
                    str(root / "runtime"),
                    "configure",
                    "--remote",
                    "drive:recordings",
                    "--timezone",
                    "Asia/Kolkata",
                    "--staging-root",
                    str(root / "staging"),
                    "--canonical-root",
                    str(root / "canonical"),
                ]
            )
            self.assertEqual(0, result)
            self.assertTrue((root / "runtime" / "config.json").exists())


if __name__ == "__main__":
    unittest.main()
