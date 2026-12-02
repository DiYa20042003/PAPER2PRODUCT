# Paper2Product: API + web UI in one CPU-only container.
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PAPER2PRODUCT_DATA_DIR=/data \
    PAPER2PRODUCT_RUNS_DIR=/data/runs \
    PORT=8000

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY run.py .
COPY backend/app backend/app
COPY backend/experiments/__init__.py backend/experiments/__init__.py
COPY backend/experiments/lenet_mnist/__init__.py backend/experiments/lenet_mnist/model.py \
     backend/experiments/lenet_mnist/metrics.py backend/experiments/lenet_mnist/run.py \
     backend/experiments/lenet_mnist/

RUN useradd --create-home appuser && mkdir -p /data && chown appuser /data
USER appuser
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health', timeout=4)"
CMD ["sh", "-c", "python run.py --host 0.0.0.0 --port ${PORT} --no-browser"]
