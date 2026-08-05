import orjson
from rest_framework.renderers import BaseRenderer


class ORJSONRenderer(BaseRenderer):
    """DRF renderer backed by orjson for fast JSON serialization."""
    media_type = 'application/json'
    format = 'json'
    encoder_class = None

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data is None:
            return b''
        return orjson.dumps(data)
