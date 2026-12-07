"""Private loopback Django instance behind the Windows Wi-Fi lab's HTTPS listener."""
import os

from .settings import *  # noqa: F403

DEBUG = False
# The local Edge polls the same loopback socket over HTTP. Phones enter through HTTPS.
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
LAB_TURN_URL = os.environ["MISSION_WIFI_TURN_URL"]
LAB_TURN_SECRET = os.environ["MISSION_WIFI_TURN_SECRET"]
