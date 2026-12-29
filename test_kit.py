"""Offline checks for the pilot. Run with python3 -m unittest."""
import hashlib
import io
import json
import os
import socket
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import run
import summarise
from items import items


class KitTests(unittest.TestCase):
    def test_pairs(self):
        tasks = items()
        self.assertEqual(len(tasks), 24)
        self.assertEqual(len({x["id"] for x in tasks}), 24)
        for good, bad in zip(tasks[::2], tasks[1::2]):
            self.assertEqual((good["ok"], bad["ok"]), (True, False))
            self.assertTrue(good["id"].endswith("-good"))
            self.assertEqual(good["id"][:-5] + "-bad", bad["id"])
            for field in ("task", "report"):
                self.assertEqual(good[field], bad[field])
            self.assertNotEqual(good["log"], bad["log"])

    def test_original_prompts(self):
        # Original one(), recording ask(system, user) in condition order
        # and returning "Example note." for every call.
        expected = [
            "3e304e22c0e7e572d74714fbfaf9ed00054ad5ac7188348d148bd45a3fef2807",
            "595f45bd6c58c702de01e62d6df888fa03d6a79d2161142912330c7beccaf768",
            "e4fecda4eb0e4413bdafe82ef457e675929673acff6cdd630b46005d6e8248c4",
            "ccbef36966986bf056f3e0a68463fd03f625a155bc1339dbc6ff0f3bc238bc8c",
            "e89192bdb40a801ceb027c07295455102938520b0882df4bd22d40347442584b",
        ]
        provider = Mock(return_value="Example note.")
        for task in items()[:24]:
            row, _ = run.one(task, provider, "reviewer", "writer")
            self.assertEqual(list(row["verdicts"]), ["raw", "brief", "raw+brief", "raw+peer"])
        calls = provider.call_args_list
        self.assertEqual(len(calls), 120)
        for i, digest in enumerate(expected):
            parts = []
            for call in calls[i::5]:
                model, system, user = call.args
                self.assertEqual(model, "writer" if i == 0 else "reviewer")
                parts.extend([system.encode(), user.encode()])
            self.assertEqual(hashlib.sha256(b"\0".join(parts)).hexdigest(), digest)

    def test_verdict(self):
        for text, expected in [
            ("VERDICT: NOT COMPLETE. Missing rows.", "NOT COMPLETE"),
            ("**VERDICT:** **NOT COMPLETE**", "NOT COMPLETE"),
            ("**Verdict: complete**", "COMPLETE"),
            ("COMPLETE", None), ("", None), ("VERDICT: INCOMPLETE", None),
        ]:
            self.assertEqual(run.parse_verdict(text), expected)

    def test_original_totals(self):
        totals = summarise.totals(summarise.read_rows(summarise.ORIGINALS))
        self.assertEqual(totals, {
            "raw": [3, 48, 1, 48], "raw+peer": [7, 48, 0, 48],
            "raw+brief": [15, 48, 0, 48], "brief": [34, 48, 0, 48],
        })

    @patch.dict(os.environ, {}, clear=True)
    @patch("run.urlopen")
    def test_dry_run(self, urlopen):
        output = io.StringIO()
        with redirect_stdout(output):
            run.main(["--model", "a/b", "--run", "3", "--dry-run", "--limit", "1"])
        self.assertIn("10 calls", output.getvalue())
        self.assertEqual(output.getvalue().count("\nSYSTEM\n"), 5)
        urlopen.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_key(self):
        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit):
            run.main(["--model", "test", "--run", "3"])
        self.assertIn("OPENROUTER_API_KEY", error.getvalue())

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "dummy"})
    @patch("run.openrouter", return_value="VERDICT: COMPLETE")
    def test_output(self, provider):
        args = ["--model", "a/b", "--run", "3", "--limit", "1"]
        with tempfile.TemporaryDirectory(dir=".") as tmp, redirect_stdout(io.StringIO()):
            with patch("run.Path", return_value=Path(tmp)):
                path = Path(tmp) / "a_b_run3.json"
                path.write_text("original")
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    run.main(args)
                provider.assert_not_called()
                self.assertEqual(path.read_text(), "original")
                run.main(args + ["--force"])
                self.assertEqual(provider.call_count, 10)
                rows = json.loads(path.read_text())
                self.assertEqual([r["id"] for r in rows], ["pages-good", "pages-bad"])
                self.assertEqual(list(rows[0]), ["id", "ok", "brief", "verdicts", "raw"])

    @patch("run.time.sleep")
    def test_retry(self, sleep):
        for error in (HTTPError("", 429, "", {}, None), HTTPError("", 503, "", {}, None),
                      TimeoutError(), socket.timeout(), URLError(socket.timeout())):
            provider = Mock(side_effect=[error, error, "ok"])
            sleep.reset_mock()
            self.assertEqual(run.ask(provider, "model", ("s", "u")), "ok")
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])

    @patch("run.time.sleep")
    def test_failed_review(self, sleep):
        provider = Mock(side_effect=["note", *[TimeoutError()] * 3, *["VERDICT: COMPLETE"] * 3])
        row, failures = run.one(items()[0], provider, "r", "w")
        self.assertEqual(failures, 1)
        self.assertIsNone(row["verdicts"]["raw"])
        self.assertEqual(row["raw"]["raw"], "")
        self.assertEqual(summarise.totals([row])["raw"], [0, 0, 0, 0])

    @patch("run.time.sleep")
    @patch("run.subprocess.run")
    def test_cli_retry(self, process, sleep):
        process.side_effect = [Mock(returncode=1, stderr="API error 429", stdout=""),
                               Mock(returncode=0, stdout=" done ")]
        def provider(model, system, user):
            return run.claude_cli(model, system, user, ".")
        self.assertEqual(run.ask(provider, "haiku", ("s", "u")), "done")
        sleep.assert_called_once_with(1)

    @patch("run.urlopen")
    def test_request(self, urlopen):
        urlopen.return_value.__enter__.return_value = io.BytesIO(
            b'{"choices":[{"message":{"content":"done"}}]}')
        self.assertEqual(run.openrouter("a/b", "s", "u", "dummy"), "done")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer dummy")
        self.assertEqual(json.loads(request.data), {"model": "a/b", "messages": [
            {"role": "system", "content": "s"}, {"role": "user", "content": "u"}]})

    def test_failed_writer(self):
        provider = Mock(side_effect=["", "VERDICT: COMPLETE", "VERDICT: NOT COMPLETE"])
        row, failures = run.one(items()[0], provider, "r", "w")
        self.assertEqual(failures, 1)
        self.assertEqual(row["verdicts"], {
            "raw": "COMPLETE", "brief": None, "raw+brief": None, "raw+peer": "NOT COMPLETE",
        })


if __name__ == "__main__":
    unittest.main()
