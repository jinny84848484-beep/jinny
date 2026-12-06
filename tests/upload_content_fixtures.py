"""Renderer stub for isolation where scheduling tests do not expose real MP4s."""
import hashlib

import upload_content_guard as guard


def content_for_mock_render(path, *, day, channel_id, title):
    title_key = guard.title_key(title)
    return {'day':day, 'channel_id':channel_id, 'title_key':title_key,
            'video_sha256':hashlib.sha256(f'fixture video:{path.name}:{title_key}'.encode()).hexdigest(),
            'opening_key':hashlib.sha256(f'fixture frame:{title_key}'.encode()).hexdigest(),
            'opening_scheme':guard.SCHEME}
