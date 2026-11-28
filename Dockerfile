# scta-api: the app only. No texts and no data are baked in:
# - the texts are downloaded from GitHub when the container starts (SCTA_TEXTS_SYNC=github, texts_sync.py) and
#   updated daily, into /data/texts inside the container (about 1.2 GB; lost on restart, downloaded again in ~1 min);
# - everything else comes from SPARQL at request time.
# So a new image is needed only when the code changes, never for a data update.
#
# The cluster is x86_64; on an Apple Silicon Mac build with --platform linux/amd64 (see DEPLOYMENT.md).
FROM python:3.13-slim

# Run as an ordinary user, not root: the app only needs to write its texts folder.
RUN useradd --create-home --uid 1000 scta && mkdir -p /data/texts && chown scta /data/texts

WORKDIR /app

# Dependencies first, in their own layer, so a code change doesn't reinstall them. lxml and the rest come as
# prebuilt wheels for linux/amd64 and arm64: no compiler needed.
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" \
      > /tmp/requirements.txt \
 && pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY src ./src
RUN pip install --no-cache-dir --no-deps . && rm -rf src build

ENV SCTA_TEXTS_SYNC=github \
    SCTA_TEXTS_DIR=/data/texts \
    PYTHONUNBUFFERED=1

USER scta
EXPOSE 8000

# One worker: the texts sync runs inside the process, and each worker would download its own copy.
# Run more containers, not more workers. Traefik strips nothing (the app serves its full public paths), so no
# --root-path; the app builds links from X-Forwarded-Proto/Host itself (web.origin).
CMD ["uvicorn", "scta_api.app:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
