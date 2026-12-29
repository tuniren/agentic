ARG RUNTIME_IMAGE=python:3.12-slim-bookworm
FROM ${RUNTIME_IMAGE}
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVER_ADDRESS=0.0.0.0 SERVER_PORT=8080
COPY wheelhouse/ /tmp/wheelhouse/
RUN pip install --no-cache-dir --no-index --find-links=/tmp/wheelhouse agentic && rm -rf /tmp/wheelhouse
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["python", "-m", "agentic"]
