# The victim image. Small on purpose: nothing here may borrow the agent's dependency
# tree, so "the demo worked" can never be a false positive from an import that happened
# to be installed in the dev venv.
#
# Design §8.1: a separate process with its own image, not a module of the `sherlog`
# package. Pinned versions match the root uv.lock so dev and cluster behave the same;
# the image deliberately does not use the uv workspace.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN pip install --no-cache-dir \
    "fastapi==0.165.2" \
    "uvicorn==0.56.0" \
    "prometheus-client==0.26.0" \
    "psycopg[binary]==3.3.10" \
    "psycopg-pool==3.3.4"

COPY checkout_api ./checkout_api

# Non-root: the victim is disposable, but it should not be privileged while being broken.
RUN useradd --uid 10001 --create-home app && chown -R app:app /app
USER app

EXPOSE 8000

# No --access-log: our own JSON line is the access log, and two formats on one stream is
# how Alloy's parser starts guessing.
CMD ["uvicorn", "checkout_api.app:app", "--host", "0.0.0.0", "--port", "8000"]
