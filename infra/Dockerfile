FROM node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS node
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt infra/constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt
COPY ws ws
COPY client/vault client/vault
COPY infra/init.py infra/audit.py infra/verify_files.py infra/integrity.py infra/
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
