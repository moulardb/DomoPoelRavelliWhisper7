FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOMOPOEL_MODE=both

WORKDIR /srv/app

COPY app ./app
COPY LICENSE ./LICENSE

RUN useradd --system --uid 10001 --home-dir /srv/app --shell /usr/sbin/nologin domopoel \
    && mkdir -p /data \
    && chown -R domopoel:domopoel /srv/app /data

USER domopoel

VOLUME ["/data"]
EXPOSE 8080

CMD ["python", "-m", "app"]
