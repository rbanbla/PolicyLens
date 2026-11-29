FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# spike: compiler for llama-cpp-python and the Qwen3 embedding model baked into the image.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake && rm -rf /var/lib/apt/lists/*
# GGML_NATIVE=OFF: the build runner CPU may differ from the one the app runs on.
RUN CMAKE_ARGS="-DGGML_NATIVE=OFF" pip install --no-cache-dir llama-cpp-python==0.3.38
RUN mkdir -p /models && python -c "import urllib.request; urllib.request.urlretrieve('https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf', '/models/Qwen3-Embedding-0.6B-Q8_0.gguf')"
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN DJANGO_SECRET_KEY=build python manage.py collectstatic --noinput
EXPOSE 3000
# The database is only reachable at run time. load_sources re-applies the data gates on every start.
# waitress sets no request time limit, so a step that waits minutes on the model is not cut off here.
CMD python manage.py migrate --noinput && python manage.py load_sources && (python embed_probe.py &) && \
    exec waitress-serve --listen=0.0.0.0:${PORT:-3000} --threads=16 --trusted-proxy='*' --trusted-proxy-headers=x-forwarded-proto server.wsgi:application
