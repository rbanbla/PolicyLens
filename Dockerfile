# VibeHub base 템플릿 Dockerfile.
#
# 반드시 지킬 조건:
#   - linux/amd64에서 빌드되어야 합니다.
#   - 컨테이너는 PORT 환경변수를 읽고 그 포트로 listen 해야 합니다 (기본 3000).
#   - 컨테이너는 GET /healthz를 200으로 응답해야 합니다.
#   - 진입점은 entrypoint.sh이며 PORT, 런타임 자동 감지, MINIAPP_RUN_CMD를 처리합니다.
#
# 아래 기본 스택(Python)을 그대로 써도 되고, 다른 언어로 바꿔도 됩니다.
# FROM 줄과 의존성 설치 단계만 교체하면 entrypoint.sh가 자동으로 런타임을 감지합니다.
#
# 언어별 FROM 예시:
#   Node:    FROM node:20-alpine        / RUN npm ci
#   Go:      멀티스테이지로 빌드 후 산출물을 /app/bin/server에 둡니다.
#   Java:    FROM eclipse-temurin:21-jre / COPY build/libs/app.jar app.jar
#   Rust:    멀티스테이지로 빌드 후 산출물을 /app/bin/server에 둡니다.
#   Vite:    멀티스테이지로 빌드 후 /app/dist를 둡니다 (entrypoint가 정적 서빙).

FROM python:3.12-slim
WORKDIR /app

# 의존성 (런타임에 맞게 교체하세요)
COPY requirements.txt* ./
RUN if [ -f requirements.txt ]; then pip install --no-cache-dir -r requirements.txt; fi

# 소스와 진입점
COPY . .
RUN mkdir -p /app/data /app/uploads /app/logs /app/config \
  && chmod +x ./entrypoint.sh

ENV PORT=3000
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '3000'), timeout=3).read()" >/dev/null

CMD ["./entrypoint.sh"]
