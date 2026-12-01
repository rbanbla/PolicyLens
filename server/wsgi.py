import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'server.settings')
application = get_wsgi_application()

from server import background  # noqa: E402  (needs the app registry get_wsgi_application sets up)

background.start()  # Model warm-up and the daily policy briefing refresh, off the request path.
