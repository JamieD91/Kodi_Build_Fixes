"""Guarded repairs for AllDebrid's opaque, signed CDN download URLs."""
import ast
from buildfixes.engine import FileChange, Incompatible, fingerprint, patch_python, sha


# Recognise the exact separately installed helper used for the initial PC/TV fix.
# Its code contains no account or device data.
EXTERNAL_HELPER_SHA256 = 'b5c19b9707d076da158a0ff11a6217f04ce81c1a6adb1f41a84c54fb31f58455'

SIGNED_HELPER = '''def _jamie_signed_download(url):
    from urllib.parse import parse_qs, urlsplit
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url.split('|', 1)[0])
        host = parsed.hostname or ''
        return (parsed.scheme == 'https'
                and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443)
                and (host == 'debrid.it' or host.endswith('.debrid.it'))
                and parsed.path == '/dl'
                and any(parse_qs(parsed.query).get('file', [])))
    except (TypeError, ValueError):
        return False
'''

VALIDATED_HELPER = '''def _jamie_validated_download_link(response, extensions):
    if not isinstance(response, dict):
        return None
    url = response.get('link')
    if not isinstance(url, str) or not url:
        return None
    if _jamie_signed_download(url):
        filename = response.get('filename')
        if not isinstance(filename, str) or not filename.lower().endswith(tuple(extensions)):
            return None
    return url
'''

SUPPORTED_HELPER = '''def _jamie_supported_resolved_url(url, extensions):
    if not isinstance(url, str) or not url:
        return False
    return (any(ext in url.lower() for ext in extensions)
            or 'plex.direct:' in url or 'torbox' in url or 'tb-cdn' in url
            or 'plugin://plugin.video.composite_for_plex' in url
            or _jamie_signed_download(url))
'''

API_BEFORE_FEN = '''def unrestrict_link(self, link):
    url = 'link/unlock'
    url_append = '&link=%s' % quote(link)
    response = self._get(url, url_append)
    try: return response['link']
    except: return None
'''

API_BEFORE_UMBRELLA = '''def unrestrict_link(self, link, returnAll=False):
    try:
        url = 'link/unlock'
        url_append = '&link=%s' % link
        response = self._get(url, url_append)
        if returnAll: return response
        else:
            try: return response['link']
            except: return None
    except: log_utils.error()
'''

UMBRELLA_GATE = "not any(x in self.url.lower() for x in video_extensions) and 'plex.direct:' not in self.url and 'torbox' not in self.url and 'tb-cdn' not in self.url and 'plugin://plugin.video.composite_for_plex' not in self.url"
UMBRELLA_GATE_AFTER = 'not _jamie_supported_resolved_url(self.url, video_extensions)'
FEN_GATE = 'not any(file_url.lower().endswith(x) for x in extensions)'
REDLIGHT_GATE = 'file_url and not any(file_url.lower().endswith(x) for x in extensions)'

TARGETS = {
    'alldebrid_umbrella': ('plugin.video.umbrella', 'resources/lib/debrid/alldebrid.py', 'AllDebrid'),
    'alldebrid_redlight': ('plugin.video.redlight', 'resources/lib/apis/alldebrid_api.py', 'AllDebridAPI'),
    'alldebrid_fenlight': ('plugin.video.fenlight', 'resources/lib/apis/alldebrid_api.py', 'AllDebridAPI'),
}


def _expr(source):
    return ast.parse(source, mode='eval').body


def _rewrite_gates(raw, pairs, count, scope=None):
    text = raw.decode('utf-8-sig')
    tree = ast.parse(text)
    node = tree
    if scope:
        from buildfixes.engine import scope_node
        node = scope_node(tree, scope)
    mapping = [(fingerprint(_expr(before)), fingerprint(_expr(after)), after) for before, after in pairs]
    found = []
    for child in ast.walk(node):
        if not isinstance(child, ast.If):
            continue
        actual = fingerprint(child.test)
        for before, after, replacement in mapping:
            if actual in (before, after):
                found.append((child.test, actual == after, replacement))
                break
    if len(found) != count:
        raise Incompatible('AllDebrid playback checks changed; expected %d recognised URL checks' % count)
    lines = text.splitlines(keepends=True)
    for test, fixed, replacement in sorted(found, key=lambda item: item[0].lineno, reverse=True):
        if fixed:
            continue
        if test.lineno != test.end_lineno:
            raise Incompatible('Multiline URL check needs review before repair')
        line = lines[test.lineno - 1]
        lines[test.lineno - 1] = line[:test.col_offset] + replacement + line[test.end_col_offset:]
    changed = ''.join(lines).encode('utf-8')
    if raw.startswith(b'\xef\xbb\xbf'):
        changed = b'\xef\xbb\xbf' + changed
    compile(changed, '<signed URL repair>', 'exec')
    return changed


def _external_helper(engine, raw, addon, kind):
    imports = [n for n in ast.parse(raw.decode('utf-8-sig')).body if isinstance(n, ast.ImportFrom)
               and (n.module or '').endswith('jamie_alldebrid_urls')]
    if not imports:
        return False
    module = ('resources.lib.modules.' if addon == 'plugin.video.umbrella' else 'modules.') + 'jamie_alldebrid_urls'
    expected = {
        'api': {('validated_download_link', '_jamie_validated_download_link')},
        'fen_api': {('validated_download_link', '_jamie_validated_download_link'),
                    ('is_signed_alldebrid_download', '_jamie_signed_download')},
        'sources': {('is_supported_resolved_url', '_jamie_supported_resolved_url')},
    }[kind]
    if len(imports) != 1 or imports[0].module != module or {(n.name, n.asname) for n in imports[0].names} != expected:
        raise Incompatible('An unfamiliar external signed URL repair is installed')
    helper = engine.read('addons/' + addon + '/resources/lib/modules/jamie_alldebrid_urls.py')
    if sha(helper) != EXTERNAL_HELPER_SHA256:
        raise Incompatible('External signed URL helper changed; left untouched')
    if any(isinstance(n, ast.FunctionDef) and n.name.startswith('_jamie_')
           for n in ast.parse(raw.decode('utf-8-sig')).body):
        raise Incompatible('Mixed external and inline signed URL helpers need review')
    return True


def _helper_operation(api):
    return {'kind': 'module_block',
            'names': ['_jamie_signed_download', '_jamie_validated_download_link' if api else '_jamie_supported_resolved_url'],
            'after': SIGNED_HELPER + '\n' + (VALIDATED_HELPER if api else SUPPORTED_HELPER)}


def inspect(engine, plan, recipe):
    addon, tail, classname = TARGETS[recipe['id']]
    relative = 'addons/' + addon + '/' + tail
    original = engine.read(relative)
    umbrella = addon == 'plugin.video.umbrella'
    external = _external_helper(engine, original, addon, 'api' if umbrella else 'fen_api')
    before = API_BEFORE_UMBRELLA if umbrella else API_BEFORE_FEN
    after = before.replace("return response['link']", 'return _jamie_validated_download_link(response, supported_video_extensions())')
    operations = [{'kind': 'definition', 'scope': [classname], 'name': 'unrestrict_link',
                   'before': [before], 'after': after, 'allow_missing': False}]
    if not external:
        operations.insert(0, _helper_operation(True))
    changed = patch_python(original, operations)
    if not umbrella:
        gate = REDLIGHT_GATE if addon == 'plugin.video.redlight' else FEN_GATE
        changed = _rewrite_gates(changed, [(gate, gate + ' and not _jamie_signed_download(file_url)')],
                                 1, [classname, 'resolve_magnet'])
    if changed != original:
        plan.files.append(FileChange(relative, original, changed))
    if umbrella:
        relative = 'addons/' + addon + '/resources/lib/modules/sources.py'
        original = engine.read(relative)
        external = _external_helper(engine, original, addon, 'sources')
        changed = original if external else patch_python(original, [_helper_operation(False)])
        changed = _rewrite_gates(changed, [(UMBRELLA_GATE, UMBRELLA_GATE_AFTER)], 3)
        if changed != original:
            plan.files.append(FileChange(relative, original, changed))
