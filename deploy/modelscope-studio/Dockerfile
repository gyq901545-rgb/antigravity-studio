FROM python:3.12-slim

WORKDIR /app

# Copy only the web studio app (Standalone Relay Mode — zero CLI required)
COPY apps/antigravity-web/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY apps/antigravity-web /app

# ModelScope Studio Docker SDK exposes port 7860 by default
ENV AGY_BIND=0.0.0.0
ENV PORT=7860
ENV AGY_STANDALONE_RELAY=1
ENV AGY_STATE_DIR=/tmp/antigravity-web-state

EXPOSE 7860

CMD ["python3", "-u", "/app/server.py"]
