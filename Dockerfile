# Compile the optional C++20 engine into a wheel, then keep the runtime free of compilers.
FROM python:3.12-slim AS native
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY engine /engine
RUN pip wheel --no-cache-dir --wheel-dir /wheels /engine

FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src/earprint src/earprint
COPY --from=native /wheels /wheels
RUN pip install --no-cache-dir . /wheels/*.whl && rm -rf /wheels \
  && python -c "import earprint_native"
# Opt-in. In a Linux container on an Apple M2 the native path returned identical
# responses but took 8.3 ms vs 4.3 ms median per warm match and twice the memory
# (1.24 GiB vs 608 MiB), so NumPy stays the default. Set to 1 to compare.
ENV EARPRINT_NATIVE=0
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","earprint.api:container_app","--factory","--host","0.0.0.0","--port","8000"]
