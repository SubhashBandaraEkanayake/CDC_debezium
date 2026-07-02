# Build with: az acr build --registry <your-acr> --image cdc-consumer:<tag> .
# See docs/07-build-and-deploy.md for the full build and deploy process.

FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    librdkafka-dev build-essential curl \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./

EXPOSE 8000 8001
CMD ["python", "consumer.py"]
