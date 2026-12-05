# Reference ledger (CHG-2026-12-05-reference-ledger). Standard library only.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
COPY app/ledger.py /app/ledger.py
ENV LEDGER_DB=/data/ledger.db \
    LEDGER_PORT=8080 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["python3", "/app/ledger.py"]
