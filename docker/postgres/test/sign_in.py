"""Signs in through web, api and Keycloak: python -I sign_in.py WEB_URL USER PASSWORD"""

import html
import http.cookiejar
import re
import sys
import urllib.parse
import urllib.request

web, username, password = sys.argv[1:]


class Localhost(http.cookiejar.DefaultCookiePolicy):
    """Browsers send Secure cookies to http://localhost, Python does not."""

    def return_ok_secure(self, cookie, request):
        return True


cookies = http.cookiejar.CookieJar(Localhost())
browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
page = browser.open(f"{web}/api/auth/login", timeout=60)
form = re.search(r'<form[^>]*\saction="([^"]+)"', page.read().decode())
if not form:
    sys.exit(f"no sign-in form at {page.url}")
data = urllib.parse.urlencode({"username": username, "password": password}).encode()
page = browser.open(html.unescape(form[1]), data, timeout=60)
if urllib.parse.urlsplit(page.url).path != "/dashboard" or page.status != 200:
    sys.exit(f"not signed in: {page.status} {page.url}")
print(f"PASS  {username} is signed in and the dashboard opens")
