# Jamie AllDebrid signed URL compatibility repair, 2026-12-05.
from urllib.parse import parse_qs, urlsplit


def is_signed_alldebrid_download(url):
    """Recognise the observed AllDebrid CDN endpoint, without altering its token."""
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


def validated_download_link(response, extensions):
    """Use AllDebrid's filename to validate an opaque signed download URL."""
    if not isinstance(response, dict):
        return None
    url = response.get('link')
    if not isinstance(url, str) or not url:
        return None
    if is_signed_alldebrid_download(url):
        filename = response.get('filename')
        if not isinstance(filename, str) or not filename.lower().endswith(tuple(extensions)):
            return None
    return url


def is_supported_resolved_url(url, extensions):
    """Preserve Umbrella's existing exceptions and allow validated AllDebrid URLs.

    AllDebrid's unrestrict_link validates the API filename before returning a
    signed URL to this gate. Other providers retain their existing URL checks.
    """
    if not isinstance(url, str) or not url:
        return False
    return (any(ext in url.lower() for ext in extensions)
            or 'plex.direct:' in url or 'torbox' in url or 'tb-cdn' in url
            or 'plugin://plugin.video.composite_for_plex' in url
            or is_signed_alldebrid_download(url))
