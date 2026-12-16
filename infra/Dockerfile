FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ws ws
COPY client/vault client/vault
COPY infra/init.py infra/audit.py infra/verify_files.py infra/
RUN chmod -R a+rX /app
USER 1000:1000
CMD ["uvicorn","ws.main:app","--host","0.0.0.0","--port","8743","--ssl-certfile","/private/server.crt","--ssl-keyfile","/private/tls.key","--no-access-log","--no-proxy-headers"]

FROM runtime AS test
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY tests tests
COPY infra infra
USER root
RUN chmod -R a+rX /app
USER 1000:1000
