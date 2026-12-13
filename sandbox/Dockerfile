# Sandbox image for running the target repository's tests.
# Containers from it run with --network none, memory/CPU/PID limits, and only
# the workspace copy mounted.
FROM python:3.12-slim
RUN pip install --no-cache-dir "pytest==8.3.4" && useradd -m runner
USER runner
