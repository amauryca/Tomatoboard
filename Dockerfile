FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py engine.py storage.py ./
RUN useradd --create-home bot && mkdir -p /app/data && chown bot:bot /app/data
USER bot
ENV PYTHONUNBUFFERED=1 DATABASE_PATH=/app/data/tomatoes.sqlite3
VOLUME ["/app/data"]
CMD ["python", "bot.py"]
