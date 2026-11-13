#!/bin/sh
# VibeHub base 템플릿 진입점.
# 로컬 테스트와 Docker CMD 양쪽에서 그대로 사용합니다.
#
# 동작:
#   - PORT 환경변수를 따르고 기본값은 3000입니다.
#   - 현재 디렉터리에서 런타임을 감지해 표준 실행 명령을 호출합니다.
#   - MINIAPP_RUN_CMD 환경변수가 있으면 그 명령을 최우선으로 실행합니다.
#
# 사용 예:
#   로컬:    ./entrypoint.sh           # 기본 :3000
#            PORT=4000 ./entrypoint.sh # 다른 포트
#   Docker:  CMD ["./entrypoint.sh"]
#   커스텀:  MINIAPP_RUN_CMD='./my-server --port $PORT' ./entrypoint.sh

set -eu

: "${PORT:=3000}"
export PORT

run() {
  echo "[miniapp] :$PORT — $*"
  exec "$@"
}

# 1) 사용자 지정 실행 명령이 있으면 그대로 사용한다.
if [ -n "${MINIAPP_RUN_CMD:-}" ]; then
  echo "[miniapp] using MINIAPP_RUN_CMD"
  exec sh -c "$MINIAPP_RUN_CMD"
fi

# 2) 미리 빌드한 단일 실행 파일.
if [ -x "./bin/server" ]; then
  run ./bin/server
fi

# 3) Java jar (빌드 산출물이 루트에 있는 경우).
for _jar in ./*.jar; do
  [ -f "$_jar" ] || continue
  if command -v java >/dev/null 2>&1; then
    run java -jar "$_jar"
  fi
done

# 4) Python (app.py 우선, 그다음 main.py).
for _py in app.py main.py; do
  [ -f "$_py" ] || continue
  if command -v python3 >/dev/null 2>&1; then
    run python3 "$_py"
  elif command -v python >/dev/null 2>&1; then
    run python "$_py"
  fi
done

# 5) Node (package.json의 start 스크립트).
if [ -f "package.json" ] && command -v npm >/dev/null 2>&1; then
  run npm start
fi

# 6) Go 소스.
if [ -f "go.mod" ] && command -v go >/dev/null 2>&1; then
  run go run .
fi

# 7) Rust 소스.
if [ -f "Cargo.toml" ] && command -v cargo >/dev/null 2>&1; then
  run cargo run --release
fi

# 8) 정적 SPA (예: Vite 빌드 결과).
if [ -f "dist/index.html" ]; then
  if command -v python3 >/dev/null 2>&1; then
    run python3 -m http.server "$PORT" --directory dist
  elif command -v npx >/dev/null 2>&1; then
    run npx --yes serve -s dist -l "$PORT"
  fi
fi

# 9) 감지 실패: 사용자에게 다음 단계를 안내한다.
cat >&2 <<'MSG'
[miniapp] 실행할 진입점을 찾지 못했습니다.

다음 중 하나를 준비하세요:
  - app.py / main.py         (Python)
  - package.json             (Node, npm start)
  - go.mod                   (Go, go run .)
  - Cargo.toml               (Rust, cargo run --release)
  - *.jar                    (Java, java -jar)
  - dist/index.html          (정적 SPA)
  - bin/server               (사전 빌드된 실행 파일)

또는 MINIAPP_RUN_CMD 환경변수에 실행 명령을 지정하세요:
  MINIAPP_RUN_CMD='./my-server --port $PORT' ./entrypoint.sh
MSG
exit 1
