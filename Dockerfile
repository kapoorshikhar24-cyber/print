FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PRINTFLOW_HOST=0.0.0.0 \
    PORT=5000 \
    PRINTFLOW_DEBUG=0

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt gunicorn psycopg2-binary

COPY . .

RUN mkdir -p uploads printed_output temp logs backups && \
    useradd -m printflow && \
    chown -R printflow:printflow /app

USER printflow
EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--threads", "4", "--timeout", "120", "app:app"]
