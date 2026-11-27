FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt requirements-ci.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt -c requirements-ci.txt && \
    mkdir data && chown 10001:10001 data

COPY app/ app/
COPY alembic/ alembic/
COPY alembic.ini ./

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
