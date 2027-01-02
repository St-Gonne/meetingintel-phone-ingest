from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meetingintel_phone.chunks import ReviewSet, Segment, _automatic_groups, format_review, parse_start
from meetingintel_phone.cli import build_parser, main


def review_fixture(timings: list[tuple[str, float]]) -> ReviewSet:
    segments = tuple(
        Segment(
            object_id=f"synthetic-remote-id-{number}",
            source_path=Path("/synthetic-private-path") / name,
            relative_path=Path(name),
            started_at=parse_start(name, "Asia/Kolkata"),
            duration_seconds=duration,
            size=4,
            sha256=str(number) * 64,
        )
        for number, (name, duration) in enumerate(timings, 1)
    )
    suggested_groups, reason = _automatic_groups(segments)
    return ReviewSet(segments[0].started_at.date(), segments, suggested_groups, reason)


class CliTests(unittest.TestCase):
    def run_review(self, reviews: list[ReviewSet], *flags: str) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as temporary:
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch("meetingintel_phone.cli.collect_review_sets", return_value=reviews), \
                 patch("meetingintel_phone.cli.normalize") as normalize, \
                 patch("meetingintel_phone.cli._prompt") as prompt, \
                 contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = main(["--runtime-root", temporary, "review", *flags])
                normalize.assert_not_called()
                prompt.assert_not_called()
            self.assertEqual([], list(Path(temporary).iterdir()))
            return result, stdout.getvalue(), stderr.getvalue()

    def test_json_dry_run_safe_group(self) -> None:
        review = review_fixture([
            ("2026_07_24_12_00_00_synthetic-private-name.m4a", 900.0),
            ("2026_07_24_12_14_59.m4a", 900.0),
            ("2026_07_24_12_30_00.m4a", 100.0),
        ])
        result, output, errors = self.run_review([review], "--dry-run", "--json")
        self.assertEqual((0, ""), (result, errors))
        self.assertEqual({
            "schema_version": 1,
            "reviews": [{
                "recording_date": "2026-07-24",
                "segments": [
                    {"number": 1, "started_at": "2026-07-24T12:00:00+05:30",
                     "duration_seconds": 900.0, "ended_at": "2026-07-24T12:15:00+05:30",
                     "gap_seconds": None, "classification": "full"},
                    {"number": 2, "started_at": "2026-07-24T12:14:59+05:30",
                     "duration_seconds": 900.0, "ended_at": "2026-07-24T12:29:59+05:30",
                     "gap_seconds": -1.0, "classification": "full"},
                    {"number": 3, "started_at": "2026-07-24T12:30:00+05:30",
                     "duration_seconds": 100.0, "ended_at": "2026-07-24T12:31:40+05:30",
                     "gap_seconds": 1.0, "classification": "non_full"},
                ],
                "suggested_groups": [[1, 2, 3]],
                "suggestion_reason": review.suggestion_reason,
            }],
        }, json.loads(output))
        for private in ("synthetic-private-path", "synthetic-private-name", "synthetic-remote-id",
                        "1" * 64, "source_path", "relative_path", "sha256"):
            self.assertNotIn(private, output)

    def test_json_dry_run_ambiguous_group(self) -> None:
        review = review_fixture([
            ("2026_07_24_12_00_00.m4a", 900.0),
            ("2026_07_24_12_15_01.m4a", 100.0),
        ])
        result, output, errors = self.run_review([review], "--dry-run", "--json")
        self.assertEqual((0, ""), (result, errors))
        evidence = json.loads(output)["reviews"][0]
        self.assertIsNone(evidence["suggested_groups"])
        self.assertIn("ambiguous", evidence["suggestion_reason"])
        self.assertEqual(1.0, evidence["segments"][1]["gap_seconds"])

    def test_json_dry_run_empty_and_date_filter(self) -> None:
        review = review_fixture([("2026_07_24_12_00_00.m4a", 100.0)])
        for reviews, flags in (([], ()), ([review], ("--date", "2026-07-23"))):
            with self.subTest(flags=flags):
                result, output, errors = self.run_review(reviews, "--dry-run", "--json", *flags)
                self.assertEqual((0, ""), (result, errors))
                self.assertEqual({"schema_version": 1, "reviews": []}, json.loads(output))

    def test_json_requires_dry_run_before_collecting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch("meetingintel_phone.cli.collect_review_sets") as collect, \
                 contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                result = main(["--runtime-root", temporary, "review", "--json"])
            self.assertEqual(2, result)
            collect.assert_not_called()
            self.assertIn("--json requires --dry-run", stderr.getvalue())
            self.assertEqual("", stdout.getvalue())
            self.assertEqual([], list(Path(temporary).iterdir()))

    def test_text_dry_run_is_unchanged(self) -> None:
        review = review_fixture([("2026_07_24_12_00_00.m4a", 100.0)])
        result, output, errors = self.run_review([review], "--dry-run")
        self.assertEqual((0, format_review(review) + "\n", ""), (result, output, errors))

    def test_commands_parse(self) -> None:
        parser = build_parser()
        self.assertEqual("fetch", parser.parse_args(["fetch", "--dry-run"]).command)
        self.assertEqual("status", parser.parse_args(["status"]).command)
        self.assertEqual("review", parser.parse_args(["review", "--dry-run"]).command)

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
