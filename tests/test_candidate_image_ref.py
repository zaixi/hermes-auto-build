"""Exercise the real output writer without GitHub, registry credentials or Docker."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/candidate_image_ref.py'
SHA = '0123456789abcdef0123456789abcdef01234567'


class CandidateImageRefTests(unittest.TestCase):
    def run_writer(self, **overrides):
        self.assertTrue(SCRIPT.is_file(), 'candidate output writer is missing')
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'output'
            output.touch()
            env = {
                'BASE_TAG': 'v1.0.0', 'GITHUB_SHA': SHA,
                'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1',
                'GITHUB_REPOSITORY': 'Example/Hermes-Build',
                'DOCKERHUB_USERNAME': 'example',
                'GITHUB_OUTPUT': str(output),
            }
            result = subprocess.run([sys.executable, str(SCRIPT)],
                                    env={**os.environ, **env, **overrides},
                                    capture_output=True, text=True, check=False)
            return result, output.read_text()

    def test_emits_one_candidate_ref_bound_to_version_source_and_run(self):
        result, output = self.run_writer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.splitlines(), [
            'base_tag=v1.0.0',
            f'image=docker.io/example/hermes-agent:candidate-v1.0.0-{SHA[:12]}-123-1',
        ])
        retry, retry_output = self.run_writer(GITHUB_RUN_ATTEMPT='2')
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(retry_output.splitlines()[-1], output.splitlines()[-1][:-1] + '2')
        self.assertNotIn('latest', output)
        self.assertLessEqual(len(output.splitlines()[-1].rsplit(':', 1)[-1]), 128)

    def test_rejects_invalid_tags_and_metadata_without_output_or_input_echo(self):
        cases = {
            'BASE_TAG': ('latest', 'stable', '1.0.0', 'v1.0.0-rc.1', 'v01.0.0',
                         'v1.0.0\nimage=ghcr.io/example/hermes-build:latest',
                         'v1.0.0,latest', 'v1.0.0 ', 'v1.0.0@sha256:abc',
                         'v1.0.$(id)', 'v1.０.0', 'v12345.0.0', ''),
            'GITHUB_SHA': ('a' * 39, 'a' * 41, 'z' * 40),
            'GITHUB_RUN_ID': ('0', '-1', '1\npush=true', '1' * 21),
            'GITHUB_RUN_ATTEMPT': ('0', '1,latest'),
            'GITHUB_REPOSITORY': ('example/../prod', 'example/prod:latest',
                                  'example/prod\nimage=stable', 'example//prod'),
            'DOCKERHUB_USERNAME': ('ExampleUser', 'example/prod', 'example:latest',
                                   'example\nimage=latest', '', 'example user'),
        }
        for key, values in cases.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    result, output = self.run_writer(**{key: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(output, '')
                    self.assertEqual(result.stdout, '')
                    self.assertEqual(result.stderr, f'Invalid {key}\n')


if __name__ == '__main__':
    unittest.main()
