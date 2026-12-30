FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/data

RUN useradd --create-home --home-dir /data --uid 10001 moneyvault \
    && mkdir -p /app /data/.config/moneyvault \
    && chmod 700 /data/.config/moneyvault \
    && chown -R moneyvault:moneyvault /app /data

WORKDIR /app
COPY requirements.txt pyproject.toml README.md LICENSE ./
COPY warehouse ./warehouse
COPY connectors ./connectors
COPY scripts ./scripts

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --no-deps -e . \
    && pip install --no-cache-dir -r requirements.txt

USER moneyvault
VOLUME ["/data/.config/moneyvault"]

ENTRYPOINT ["moneyvault"]
CMD ["--help"]
