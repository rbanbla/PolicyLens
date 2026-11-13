import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MiniAppHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            self._send_json({"ok": True})
            return
        if self.path in ("/", "/index.html"):
            self._send_html(
                """<!doctype html>
<html lang="ko">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>VibeHub 미니앱</title>
  </head>
  <body>
    <main>
      <p>VibeHub 기본 미니앱</p>
      <h1>생성 직후 바로 실행되는 안전한 시작점입니다.</h1>
      <p>
        이 화면은 기본 템플릿의 샘플 서버입니다. 업무 기능을 만들 때는 이 파일을 수정하거나
        원하는 런타임으로 교체하되, <code>PORT</code>와 <code>/healthz</code> 계약은 유지하세요.
      </p>
      <ul>
        <li><code>./entrypoint.sh</code> 또는 <code>entrypoint.cmd</code>로 로컬 실행</li>
        <li><code>GET /healthz</code>는 배포 헬스체크용 200 응답</li>
        <li>사용자에게 보이는 문구는 한국어 기본</li>
      </ul>
    </main>
  </body>
</html>"""
            )
            return
        self.send_error(404, "Not found")

    def log_message(self, format, *args):
        print("[miniapp]", format % args)

    def _send_json(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    port = int(os.environ.get("PORT", "3000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), MiniAppHandler)
    print(f"[miniapp] listening on :{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
