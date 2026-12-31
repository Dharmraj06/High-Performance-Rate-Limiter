# One image with three roles: demo shop, risk service and traffic for the demo.
# Build context: the repository root.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.lock .
# Only what these roles import, in the pinned versions. Training needs more, and so
# does models/xgboost; neither is used here.
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore -c requirements.lock \
    aiohttp fastapi hiredis numpy python-multipart redis uvicorn
COPY riskgate riskgate
COPY models models
USER nobody
CMD ["python", "-m", "riskgate.service"]
