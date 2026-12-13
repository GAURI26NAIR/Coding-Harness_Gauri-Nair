# Sandbox image for running the target repository's checks.
# Containers from it run with --network none, memory/CPU/PID limits, and only
# the workspace copy (and read-only acceptance checks) mounted.
FROM python:3.12-slim
RUN pip install --no-cache-dir "pytest==8.3.4" "pyflakes==3.2.0" && useradd -m runner
USER runner
