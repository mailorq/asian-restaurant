import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from mcp_server.tools import server  # noqa: E402

BODY_MAX = 64 * 1024

application = server.streamable_http_app(
    # nothing is kept between calls, so any worker serves any of them
    stateless_http=True,
    json_response=True,
    max_request_body_size=BODY_MAX,
    transport_security=TransportSecuritySettings(allowed_hosts=settings.MCP_ALLOWED_HOSTS),
)
