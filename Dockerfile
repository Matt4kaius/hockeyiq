FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOCKEYIQ_DB=/data/hockeyiq.sqlite3
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir gunicorn==23.0.0 \
    && useradd --system --uid 10001 --home-dir /app hockeyiq \
    && install -d -o hockeyiq -g hockeyiq /app /data
WORKDIR /app
COPY . /app
USER hockeyiq
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", "--timeout", "140", "wsgi:application"]
