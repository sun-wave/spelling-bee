FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 DATABASE_PATH=/data/spelling_bee.db

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY assets ./assets

RUN useradd --create-home bot && mkdir /data && chown bot /data
USER bot

EXPOSE 8080
HEALTHCHECK --start-period=60s CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8080\")}/healthz', timeout=5)"

CMD ["python", "main.py"]
