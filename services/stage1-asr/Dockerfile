FROM python:3.11-slim
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY services/stage1-asr/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/stage1-asr/src/ ./src/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app
ENV PYTHONUNBUFFERED=1
CMD ["python", "src/main.py"]
