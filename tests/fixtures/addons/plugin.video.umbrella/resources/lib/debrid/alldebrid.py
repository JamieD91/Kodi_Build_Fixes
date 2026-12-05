def supported_video_extensions():
    return ['.mkv', '.mp4']

class AllDebrid:
    def unrestrict_link(self, link, returnAll=False):
        try:
            url = 'link/unlock'
            url_append = '&link=%s' % link
            response = self._get(url, url_append)
            if returnAll: return response
            else:
                try: return response['link']
                except: return None
        except: log_utils.error()
