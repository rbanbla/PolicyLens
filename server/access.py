import hmac
import os
from django.http import HttpResponse, HttpResponseRedirect

COOKIE = 'policylens_demo'
PAGE = '''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PolicyLens</title>
<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f5f7fa;font:15px -apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif;color:#202d39}}
form{{display:grid;gap:12px;width:min(320px,calc(100% - 48px));padding:28px;border-radius:20px;background:#fff;box-shadow:0 12px 46px rgba(62,83,115,.08)}}
input,button{{font:inherit;padding:12px 14px;border-radius:12px;border:1px solid #dce1e8}}button{{border:0;background:#3478f6;color:#fff;font-weight:600}}p{{margin:0;color:#b4473c;font-size:13px}}</style></head>
<body><form method="post"><strong>PolicyLens</strong><input type="password" name="password" placeholder="비밀번호 · Password" autofocus required>{error}<button>들어가기 · Enter</button></form></body></html>'''


class DemoPassword:
    """With POLICYLENS_DEMO_PASSWORD set at launch, every page first asks for it, so a demo opened to the internet cannot spend the model key.
    A plain form, not the browser's login box, which in-app browsers never show. Unset, it does nothing; the health probe stays open."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.password = os.environ.get('POLICYLENS_DEMO_PASSWORD', '')

    def __call__(self, request):
        if not self.password or request.path == '/healthz' or request.get_signed_cookie(COOKIE, default='', salt=COOKIE) == 'ok':
            return self.get_response(request)
        if request.method == 'POST' and 'password' in request.POST:
            if hmac.compare_digest(request.POST['password'].encode(), self.password.encode()):
                response = HttpResponseRedirect(request.get_full_path())
                response.set_signed_cookie(COOKIE, 'ok', salt=COOKIE, max_age=7 * 24 * 3600, httponly=True, samesite='Lax')
                return response
            return HttpResponse(PAGE.format(error='<p>비밀번호가 맞지 않아요.</p>'), status=401)
        return HttpResponse(PAGE.format(error=''), status=401)
