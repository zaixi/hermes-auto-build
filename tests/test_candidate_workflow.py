"""Offline checks for the candidate workflow's trigger and publication boundary."""
from pathlib import Path
import re
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/build-candidate.yml'
GATES = ('test_candidate_image_ref.py', 'test_candidate_workflow.py',
         'test_image_dependencies.py', 'test_image_tools.py', 'test_sealed_drift_gate.py')


class CandidateWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(WORKFLOW.is_file(), 'candidate workflow is missing')
        self.workflow = re.sub(r'(?m)^ *#.*\n', '', WORKFLOW.read_text())
        self.header, self.publish = self.workflow.split('\njobs:\n  publish:\n')
        preamble, raw_steps = self.publish.split('    steps:\n')
        self.preamble = preamble
        self.steps = [b.strip('\n') for b in re.split(r'^      - name: ', raw_steps,
                                                      flags=re.MULTILINE) if b.strip()]

    def test_manually_dispatches_only_and_never_runs_in_production_repo(self):
        event = re.search(r'^on:\n((?:  .*\n)+)', self.header, re.MULTILINE)
        assert event is not None, 'missing on block'
        self.assertEqual(re.findall(r'^  ([\w-]+):', event[1], re.MULTILINE), ['workflow_dispatch'])
        self.assertEqual(re.findall(r'^      ([\w-]+):', event[1], re.MULTILINE), ['base_tag'])
        # A skipped job-level `if` still reports success; the guard must fail the run.
        self.assertEqual(re.findall(r'^    if: (.+)$', self.preamble, re.MULTILINE), [])
        guard = self.steps[0]
        self.assertTrue(guard.startswith('Refuse to run outside the approved repository and ref'))
        for fragment in ('"$EVENT" != "workflow_dispatch"',
                         '"$REF" != "refs/heads/main"',
                         '"$REPOSITORY" != "zaixi/hermes-auto-build"'):
            self.assertIn(fragment, guard)
        self.assertEqual(guard.count('exit 1'), 3)
        self.assertNotRegex(self.publish, r'(?m)^ {0,2}\S')

    def test_only_one_uncached_build_can_publish_and_inputs_are_validated(self):
        actions = re.findall(r'^        uses: ([^@\s]+)@([0-9a-f]{40})(?: # .+)?$',
                             self.workflow, re.MULTILINE)
        self.assertEqual([name for name, _ in actions], [
            'actions/checkout', 'docker/setup-buildx-action', 'docker/login-action',
            'docker/build-push-action',
        ])
        self.assertEqual(len(re.findall(r'(?m)^\s*uses:', self.workflow)), len(actions))
        self.assertEqual(len(self.steps), 11)
        self.assertRegex(self.steps[1], r'\n          ref: \$\{\{ github\.sha \}\}\n          persist-credentials: false$')
        self.assertEqual(self.steps[2].split('\n', 1)[1],
                         '        id: candidate\n        env:\n'
                         '          BASE_TAG: ${{ inputs.base_tag }}\n'
                         '          DOCKERHUB_USERNAME: ${{ secrets.DOCKERHUB_USERNAME }}\n'
                         '        run: python3 scripts/candidate_image_ref.py')
        self.assertEqual([step.split('\n', 1)[1] for step in self.steps[3:8]], [
            f'        run: python3 -m unittest discover -s tests -p {gate} -v' for gate in GATES
        ])
        self.assertEqual(self.steps[9].split('        with:\n')[1],
                         '          registry: docker.io\n'
                         '          username: ${{ secrets.DOCKERHUB_USERNAME }}\n'
                         '          password: ${{ secrets.DOCKERHUB_TOKEN }}')
        self.assertEqual(self.steps[10].split('        with:\n')[1].splitlines(), [
            '          context: .', '          file: ./Dockerfile',
            '          platforms: linux/amd64', '          pull: true', '          no-cache: true',
            '          build-args: BASE_TAG=${{ steps.candidate.outputs.base_tag }}',
            '          push: true', '          tags: ${{ steps.candidate.outputs.image }}',
            '          labels: |',
            '            org.opencontainers.image.source=https://github.com/${{ github.repository }}',
            '            org.opencontainers.image.revision=${{ github.sha }}',
        ])
        self.assertEqual(len(re.findall(r'(?m)^\s*run:', self.workflow)), 2 + len(GATES))
        self.assertNotRegex(self.publish, r'(?m)^ {8}(?:if|continue-on-error):')
        self.assertNotRegex(self.workflow, r'(?m)^\s*(?:environment|secrets|secret-envs|secret-files):')

    def test_only_repository_read_is_granted(self):
        self.assertEqual(re.findall(r'(?m)^permissions:.*$', self.header), ['permissions: {}'])
        self.assertEqual(re.findall(r'^    permissions:\n((?:      .*\n)+)', self.preamble,
                                    re.MULTILINE), ['      contents: read\n'])


if __name__ == '__main__':
    unittest.main()
