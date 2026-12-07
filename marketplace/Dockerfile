# Ticket Progress marketplace server. Python standard library only.
#   docker build -t ticket-progress-marketplace marketplace/
#   docker run -d -p 8787:8787 -v tpm-data:/data -e MARKETPLACE_REGISTRATION=invite \
#     -e MARKETPLACE_INVITE_CODE=<code> ticket-progress-marketplace
FROM python:3.12-slim
RUN useradd --system --uid 10001 market && mkdir /data && chown market /data
WORKDIR /app
COPY marketplace_server.py .
USER market
ENV MARKETPLACE_DB=/data/marketplace.db PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8787
CMD ["python3", "marketplace_server.py", "serve", "--host", "0.0.0.0", "--port", "8787"]
