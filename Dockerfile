FROM python:3.14-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY office office
RUN useradd --uid 1000 office
USER office
HEALTHCHECK --interval=30s --timeout=15s --start-period=20s CMD ["python", "-c", "import os, urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/healthz', timeout=12)"]
CMD ["python", "-m", "office.app"]
