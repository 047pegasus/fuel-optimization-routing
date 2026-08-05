FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# System deps needed by django.contrib.gis (PostGIS backend) and psycopg2.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gdal-bin libgdal-dev gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Non-root user for safety.
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["sh", "-c", "python manage.py migrate --noinput && \
    python manage.py loaddata fuel_stations --skip-checks 2>/dev/null || true && \
    python manage.py backfill_locations && \
    python manage.py collectstatic --noinput && \
    gunicorn fuel_router.wsgi:application --bind 0.0.0.0:8000 --workers 4 --threads 8 --timeout 120 --keep-alive 5"]
