FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml requirements.lock ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --retries 5 --timeout 60 -r requirements.lock
COPY app ./app
RUN --mount=type=cache,target=/root/.cache/pip pip install --no-deps .
COPY alembic.ini ./
COPY migrations ./migrations
RUN useradd --create-home appuser && mkdir /app/runtime && chown appuser:appuser /app/runtime
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
