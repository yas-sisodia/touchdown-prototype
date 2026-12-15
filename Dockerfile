FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 TOUCHDOWN_STORE=firestore
COPY requirements-cloud.txt .
RUN pip install --no-cache-dir -r requirements-cloud.txt
COPY app app
# one worker only: the in-memory working copy must not be duplicated
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips=*"]
