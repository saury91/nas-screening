FROM python:3.12-slim

WORKDIR /app

# 依赖单独一层：只有 requirements 变化时才重新安装
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py /app/app.py

ENV MUSICDL_ADAPTER_HOST=0.0.0.0 \
    MUSICDL_ADAPTER_PORT=8078 \
    MUSICDL_CACHE_DIR=/cache \
    PYTHONUNBUFFERED=1

EXPOSE 8078

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8078/health',timeout=3)"

CMD ["python3", "/app/app.py"]
