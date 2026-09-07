FROM python:3.11-slim AS runtime-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ./
COPY adapters ./adapters
COPY app ./app
COPY domain ./domain
COPY settings ./settings
COPY configs ./configs
COPY abis ./abis

FROM runtime-base AS test

COPY requirements-dev.txt pytest.ini Dockerfile .dockerignore ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests ./tests
COPY scripts ./scripts
RUN pytest tests/
RUN touch /tmp/arbitrage-tests-passed

FROM runtime-base AS runtime

# Force the test stage for the default image without copying its dependencies.
COPY --from=test /tmp/arbitrage-tests-passed /opt/arbitrage/tests-passed

CMD ["python", "main.py"]
