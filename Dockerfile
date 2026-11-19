FROM python:3.12-slim

# Print logs straight away and don't write .pyc files.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy only the dependency file first. Docker caches this layer,
# so changing code does not reinstall every package.
COPY pyproject.toml ./
RUN mkdir -p src/commercelake && touch src/commercelake/__init__.py \
    && pip install -e .

# Now copy the real code. "-e" (editable) install points at /app/src,
# so the copied code is used without reinstalling.
COPY src ./src
COPY alembic.ini ./
COPY migrations ./migrations
COPY dbt ./dbt

EXPOSE 8000
CMD ["uvicorn", "commercelake.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
