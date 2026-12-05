import ast
import hashlib
import tempfile
from types import SimpleNamespace
import unittest
from urllib.parse import quote

from support import make_engine, PROJECT
from buildfixes import alldebrid_urls as repair
from buildfixes.engine import Incompatible


IDS = ['alldebrid_umbrella', 'alldebrid_redlight', 'alldebrid_fenlight']
SIGNED = 'https://cdn.debrid.it/dl?file=opaque%2Fsigned%3Dtoken&extra=keep'
EXTENSIONS = ['.mkv', '.mp4']


def execute(raw):
    tree = ast.parse(raw.decode('utf-8-sig'))
    tree.body = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    namespace = {'quote': quote, 'video_extensions': EXTENSIONS}
    exec(compile(tree, '<repaired source>', 'exec'), namespace)
    return namespace


class AllDebridRepairs(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.engine = make_engine(self.temp.name)

    def plan(self, identity):
        return self.engine.scan([identity])[0]

    def test_each_repair_applies_rescans_and_undoes_exactly(self):
        for identity in IDS:
            plan = self.plan(identity)
            self.assertEqual(plan.status, 'ready', (identity, plan.reason))
            originals = {f.path: f.before for f in plan.files}
            backup = self.engine.apply(plan)
            self.assertEqual(self.plan(identity).status, 'fixed')
            self.engine.undo(backup / 'manifest.json')
            self.assertEqual(self.plan(identity).status, 'ready')
            for path, raw in originals.items():
                self.assertEqual(self.engine.read(path), raw)

    def test_actual_repaired_api_methods_validate_api_filename(self):
        for identity in IDS:
            self.engine.apply(self.plan(identity))
            addon, tail, cls = repair.TARGETS[identity]
            env = execute(self.engine.read('addons/' + addon + '/' + tail))
            instance = env[cls]()
            for filename in ['video.mkv', 'video.MP4']:
                payload = {'link': SIGNED, 'filename': filename}
                instance._get = lambda *args: payload
                self.assertEqual(instance.unrestrict_link('not-sent'), SIGNED)
                if identity != 'alldebrid_umbrella':
                    self.assertEqual(instance.resolve_magnet(SIGNED, EXTENSIONS), SIGNED)
                else:
                    self.assertIs(instance.unrestrict_link('not-sent', returnAll=True), payload)
            for filename in ['archive.zip', 'video.mkv.exe', 'program.exe', '', None]:
                instance._get = lambda *args: {'link': SIGNED, 'filename': filename}
                self.assertIsNone(instance.unrestrict_link('not-sent'))
            for payload in [None, {}, {'status': 'error'}, {'link': None}]:
                instance._get = lambda *args: payload
                self.assertIsNone(instance.unrestrict_link('not-sent'))

    def test_umbrella_three_playback_paths_and_legacy_exceptions(self):
        self.engine.apply(self.plan('alldebrid_umbrella'))
        env = execute(self.engine.read('addons/plugin.video.umbrella/resources/lib/modules/sources.py'))
        instance = env['Sources']()
        for url in [SIGNED, 'https://example.invalid/video.mkv', 'https://server.plex.direct:1234/item',
                    'https://torbox.example/item', 'https://tb-cdn.example/item',
                    'plugin://plugin.video.composite_for_plex/item']:
            instance.url = url
            for method in ['playItem', 'sourcesAutoPlay', 'preResolve']:
                self.assertTrue(getattr(instance, method)())
        for url in [None, '', 'https://example.invalid/dl?file=opaque',
                    'https://cdn.debrid.it.example.invalid/dl?file=opaque',
                    'https://cdn.debrid.it/other?file=opaque', 'https://cdn.debrid.it/dl?file=',
                    'https://user:pass@cdn.debrid.it/dl?file=opaque', 'http://cdn.debrid.it/dl?file=opaque']:
            instance.url = url
            for method in ['playItem', 'sourcesAutoPlay', 'preResolve']:
                self.assertFalse(getattr(instance, method)())

    def test_unknown_api_method_and_changed_gate_are_skipped(self):
        path = self.engine.root / 'addons/plugin.video.redlight/resources/lib/apis/alldebrid_api.py'
        path.write_text(path.read_text().replace("url = 'link/unlock'", "url = 'changed-route'"))
        before = path.read_bytes()
        self.assertEqual(self.plan('alldebrid_redlight').status, 'incompatible')
        self.assertEqual(path.read_bytes(), before)
        path = self.engine.root / 'addons/plugin.video.umbrella/resources/lib/modules/sources.py'
        path.write_text(path.read_text().replace(repair.UMBRELLA_GATE, '(' + repair.UMBRELLA_GATE + ') and changed_guard', 1))
        before = path.read_bytes()
        self.assertEqual(self.plan('alldebrid_umbrella').status, 'incompatible')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.plan('alldebrid_fenlight').status, 'ready')

    def test_unknown_existing_helper_is_not_overwritten(self):
        path = self.engine.root / 'addons/plugin.video.redlight/resources/lib/apis/alldebrid_api.py'
        path.write_text(path.read_text() + '\ndef _jamie_signed_download(url):\n    return True\n')
        before = path.read_bytes()
        self.assertEqual(self.plan('alldebrid_redlight').status, 'incompatible')
        self.assertEqual(path.read_bytes(), before)

    def test_comments_bom_crlf_and_newer_version_do_not_block_recognised_code(self):
        path = self.engine.root / 'addons/plugin.video.redlight/resources/lib/apis/alldebrid_api.py'
        text = '# unrelated future comment\n' + path.read_text()
        path.write_bytes(b'\xef\xbb\xbf' + text.replace('\n', '\r\n').encode())
        plan = self.plan('alldebrid_redlight')
        self.assertEqual(plan.status, 'ready', plan.reason)
        self.engine.apply(plan)
        self.assertEqual(self.plan('alldebrid_redlight').status, 'fixed')
        self.assertTrue(path.read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertIn(b'\r\n', path.read_bytes())
        ast.parse(path.read_text(encoding='utf-8-sig'), feature_version=(3, 8))

    def test_existing_pc_tv_external_repairs_are_recognised_and_unknown_helper_refused(self):
        helper = (PROJECT / 'tests/fixtures/external_signed_helper.py').read_bytes()
        self.assertEqual(hashlib.sha256(helper).hexdigest(), repair.EXTERNAL_HELPER_SHA256)
        for identity in IDS:
            addon, tail, _ = repair.TARGETS[identity]
            target = self.engine.root / 'addons' / addon / tail
            text = target.read_text()
            text = text.replace("return response['link']", 'return _jamie_validated_download_link(response, supported_video_extensions())')
            if identity == 'alldebrid_umbrella':
                text = 'from resources.lib.modules.jamie_alldebrid_urls import validated_download_link as _jamie_validated_download_link\n' + text
                sources = self.engine.root / 'addons' / addon / 'resources/lib/modules/sources.py'
                sources.write_text('from resources.lib.modules.jamie_alldebrid_urls import is_supported_resolved_url as _jamie_supported_resolved_url\n' + sources.read_text().replace(repair.UMBRELLA_GATE, repair.UMBRELLA_GATE_AFTER))
            else:
                text = 'from modules.jamie_alldebrid_urls import validated_download_link as _jamie_validated_download_link, is_signed_alldebrid_download as _jamie_signed_download\n' + text
                gate = repair.REDLIGHT_GATE if identity == 'alldebrid_redlight' else repair.FEN_GATE
                text = text.replace(gate, gate + ' and not _jamie_signed_download(file_url)')
            target.write_text(text)
            companion = self.engine.root / 'addons' / addon / 'resources/lib/modules/jamie_alldebrid_urls.py'
            companion.parent.mkdir(parents=True, exist_ok=True)
            companion.write_bytes(helper)
            self.assertEqual(self.plan(identity).status, 'fixed', self.plan(identity).reason)
            companion.write_bytes(helper + b'\n# changed helper\n')
            self.assertEqual(self.plan(identity).status, 'incompatible')

    def test_undo_preserves_a_later_addon_update(self):
        plan = self.plan('alldebrid_umbrella')
        backup = self.engine.apply(plan)
        path = self.engine.root / plan.files[0].path
        path.write_bytes(path.read_bytes() + b'\n# later upstream update\n')
        before = path.read_bytes()
        with self.assertRaises(Incompatible):
            self.engine.undo(backup / 'manifest.json')
        self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
