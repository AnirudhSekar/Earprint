FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src/earprint src/earprint
RUN pip install --no-cache-dir .
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn","earprint.api:container_app","--factory","--host","0.0.0.0","--port","8000"]
