FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml mypy.ini ./
COPY backend ./backend
COPY worker ./worker
COPY ml ./ml
COPY alembic.ini ./
RUN pip install --no-cache-dir -e .
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
