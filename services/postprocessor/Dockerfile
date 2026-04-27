FROM python:3.11-slim
WORKDIR /app
COPY services/postprocessor/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/postprocessor/src/ ./src/
COPY shared/ ./shared/
ENV PYTHONPATH=/app/src:/app
ENV PYTHONUNBUFFERED=1
CMD ["python", "src/main.py"]
