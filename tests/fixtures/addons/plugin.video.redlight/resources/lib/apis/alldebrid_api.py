from urllib.parse import quote

def supported_video_extensions():
    return ['.mkv', '.mp4']

class AllDebridAPI:
    def unrestrict_link(self, link):
        url = 'link/unlock'
        url_append = '&link=%s' % quote(link)
        response = self._get(url, url_append)
        try: return response['link']
        except: return None

    def resolve_magnet(self, file_url, extensions):
        if file_url and not any(file_url.lower().endswith(x) for x in extensions): file_url = None
        return file_url
