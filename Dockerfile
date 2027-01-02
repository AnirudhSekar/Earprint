# Compile the optional C++20 engine into a wheel, then keep the runtime free of compilers.
FROM python:3.12-slim AS native
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY engine /engine
RUN pip wheel --no-cache-dir --wheel-dir /wheels /engine

FROM python:3.12-slim AS app
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src/earprint src/earprint
COPY --from=native /wheels /wheels
RUN pip install --no-cache-dir . /wheels/*.whl && rm -rf /wheels \
  && python -c "import earprint_native"
# On by default. In this container on an Apple M2, against the 24,982-track index,
# the native path returned identical responses to NumPy in a median 2.0-2.5 ms per
# warm match vs 3.9-4.5 ms, with the same memory (~610 MB RSS; it borrows NumPy's
# posting list). Set to 0 for the NumPy reference path. See docs/native-engine.md.
ENV EARPRINT_NATIVE=1
USER 10001:10001
EXPOSE 8000
# The app logs one JSON line per request, so uvicorn's access log is off.
CMD ["uvicorn","earprint.api:container_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log"]

# AWS Lambda variant: `docker build --target lambda`. The Lambda Web Adapter runs
# the same uvicorn server. At startup the app reads the release manifest at
# EARPRINT_INDEX_URI (S3), downloads, verifies and decodes the names and lookup
# into /tmp, then reports ready on /health. zstandard decodes the compressed
# lookup on Python 3.12 (3.14 has it in the standard library).
FROM app AS lambda
USER root
RUN pip install --no-cache-dir "boto3>=1.35,<2" "zstandard>=0.23,<1"
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter
ENV AWS_LWA_PORT=8000 \
    AWS_LWA_READINESS_CHECK_PATH=/health \
    AWS_LWA_ASYNC_INIT=true \
    EARPRINT_DATA_DIR=/tmp/earprint
USER 10001:10001

# Default target: the plain container published to GHCR.
FROM app
