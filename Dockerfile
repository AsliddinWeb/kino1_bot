FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Root bo'lmagan foydalanuvchi bilan ishlaymiz
RUN useradd --system --no-create-home --uid 10001 app && chown -R app /app
USER app

EXPOSE 8080

CMD ["sh", "-c", "alembic upgrade head && python -m app.main"]
