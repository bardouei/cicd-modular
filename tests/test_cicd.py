import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from cicd import Failure, Pipeline, safe_extract


class PipelineStateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name)
        self.pipeline = Pipeline('demo', {}, path, path)
        self.pipeline.command = lambda *args, **kwargs: ''
        self.a = {'tag': 'test:one', 'commit': '1' * 40}
        self.b = {'tag': 'test:two', 'commit': '2' * 40}

    def test_success_records_both_release_references(self):
        with patch.object(self.pipeline, 'apply') as apply:
            self.pipeline.activate(self.pipeline.state(), self.a)
            self.pipeline.activate(self.pipeline.state(), self.b)
        self.assertEqual([call.args[0] for call in apply.call_args_list], [self.a, self.b])
        self.assertEqual(self.pipeline.state()['active'], self.b)
        self.assertEqual(self.pipeline.state()['previous'], self.a)
        self.assertIsNone(self.pipeline.state()['pending'])

    def test_failed_health_check_reapplies_previous_release(self):
        with patch.object(self.pipeline, 'apply', side_effect=[None, Failure('health'), None]) as apply:
            self.pipeline.activate(self.pipeline.state(), self.a)
            with self.assertRaisesRegex(Failure, 'previous deployment state restored'):
                self.pipeline.activate(self.pipeline.state(), self.b)
        self.assertEqual([call.args[0] for call in apply.call_args_list], [self.a, self.b, self.a])
        self.assertEqual(self.pipeline.state()['active'], self.a)
        self.assertIsNone(self.pipeline.state()['pending'])

    def test_failed_recovery_leaves_a_persistent_journal(self):
        with patch.object(self.pipeline, 'apply', side_effect=[None, Failure('up'), Failure('restore')]):
            self.pipeline.activate(self.pipeline.state(), self.a)
            with self.assertRaisesRegex(Failure, 'recovery remains pending'):
                self.pipeline.activate(self.pipeline.state(), self.b)
        self.assertEqual(self.pipeline.state()['pending']['target'], self.b)
        with patch.object(self.pipeline, 'apply') as apply:
            self.pipeline.run('recover')
        apply.assert_called_once_with(self.a)
        self.assertIsNone(self.pipeline.state()['pending'])

    def test_fresh_project_never_adopts_existing_containers(self):
        with patch.object(self.pipeline, 'command', return_value='foreign-container'):
            with self.assertRaisesRegex(Failure, 'already exists'):
                self.pipeline.activate(self.pipeline.state(), self.a)
        self.assertFalse(self.pipeline.state_path.exists())

    def test_artifact_round_trip_reconstructs_generated_and_git_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            built, checkout = root / 'built', root / 'checkout'
            built.mkdir()
            checkout.mkdir()
            (built / 'dist').mkdir()
            (checkout / 'static').mkdir()
            (built / 'dist' / 'index.html').write_text('Generated')
            (checkout / 'static' / 'manual.txt').write_text('In Git')
            self.pipeline.settings['artifact'] = {
                'paths': ['dist/index.html'],
                'copy_from_source': [{'source': 'static', 'target': 'dist'}],
            }
            commit = self.a['commit']
            self.pipeline.export_artifact(built, commit)
            self.pipeline.import_artifact(checkout, commit)
            self.assertEqual((checkout / 'dist' / 'index.html').read_text(), 'Generated')
            self.assertEqual((checkout / 'dist' / 'manual.txt').read_text(), 'In Git')

    def test_artifact_for_a_different_commit_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'index.html').write_text('Generated')
            self.pipeline.settings['artifact'] = {'paths': ['index.html']}
            original = self.a['commit']
            wrong = self.b['commit']
            self.pipeline.export_artifact(root, original)
            self.pipeline.artifact_path(original).rename(self.pipeline.artifact_path(wrong))
            with self.assertRaisesRegex(Failure, 'does not match'):
                self.pipeline.import_artifact(root, wrong)

    def test_host_wide_lock_blocks_a_parallel_operation(self):
        with self.pipeline.lock():
            with self.assertRaisesRegex(Failure, 'already running'):
                with self.pipeline.lock():
                    self.fail('second lock was acquired')

    def test_adopt_verifies_existing_images_without_starting_containers(self):
        project = self.pipeline
        manifest = project.root / 'compose.yaml'
        manifest.write_text('services: {}\n')
        image_env = project.root / 'active.env'
        image = 'example/site:' + self.a['commit']
        image_env.write_text('SITE_IMAGE=' + image + '\n')
        project.settings['deploy'] = {'compose': str(manifest), 'services': ['web']}
        project.binding = {'project': 'example', 'env_files': [], 'active_env': str(image_env),
                           'image_variables': {'web': 'SITE_IMAGE'}}
        with patch.object(project, 'compose', return_value='{"services":{"web":{"image":"' + image + '"}}}') as compose:
            with patch.object(project, 'image_id', return_value='sha256:' + 'a' * 64):
                with patch.object(project, 'verify_deployment') as verify:
                    project.adopt(project.state(), self.a['commit'])
        compose.assert_called_once_with(None, 'config', '--format', 'json', capture=True)
        verify.assert_called_once()
        self.assertEqual(project.state()['active']['images']['web']['tag'], image)
        self.assertEqual(image_env.read_text(), 'SITE_IMAGE=' + image + '\n')


class SnapshotTests(unittest.TestCase):
    def test_git_snapshot_rejects_links_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            destination = root / 'src'
            destination.mkdir()
            for entry in (tarfile.TarInfo('../escape'), tarfile.TarInfo('link')):
                if entry.name == 'link':
                    entry.type = tarfile.SYMTYPE
                    entry.linkname = '../../escape'
                archive_path = root / 'source.tar'
                with tarfile.open(archive_path, 'w') as archive:
                    archive.addfile(entry, io.BytesIO())
                with self.assertRaisesRegex(Failure, 'Unsupported path'):
                    safe_extract(archive_path, destination)
                self.assertEqual(list(destination.iterdir()), [])
