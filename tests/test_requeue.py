import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "requeue.sh"


class RequeueTest(unittest.TestCase):
    def run_script(self, failures):
        """Run requeue.sh with a fake gh that fails the first `failures` calls; sleep is faked so nothing waits."""
        with tempfile.TemporaryDirectory() as tmp:
            calls = pathlib.Path(tmp, "calls")
            for name, body in (("gh", f'echo "$*" >> "{calls}"\n[ "$(wc -l < "{calls}")" -gt {failures} ]'), ("sleep", ":")):
                fake = pathlib.Path(tmp, name)
                fake.write_text(f"#!/bin/sh\n{body}\n")
                fake.chmod(0o755)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"], GITHUB_REPOSITORY="o/r")
            code = subprocess.run(["bash", str(SCRIPT), "main"], env=env).returncode
            return code, calls.read_text().splitlines()

    def test_one_call_when_it_works(self):
        self.assertEqual(self.run_script(0), (0, ["workflow run roto-live.yml --repo o/r --ref main"]))

    def test_retries_after_failures(self):
        code, calls = self.run_script(2)
        self.assertEqual((code, len(calls)), (0, 3))

    def test_gives_up(self):
        code, calls = self.run_script(99)
        self.assertEqual((code, len(calls)), (1, 4))


if __name__ == "__main__":
    unittest.main()
