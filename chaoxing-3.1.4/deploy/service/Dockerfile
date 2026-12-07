FROM python:3.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/chaoxing \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /opt/chaoxing
COPY requirements.txt requirements-service.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements-service.txt \
    && groupadd --gid 10001 course \
    && useradd --uid 10001 --gid 10001 --no-create-home course \
    && mkdir /state \
    && chown course:course /state

COPY api ./api
COPY backend ./backend
COPY resource ./resource
COPY main.py ./
USER 10001:10001
ENV CHAOXING_SERVICE_HOST=0.0.0.0 \
    CHAOXING_SERVICE_PORT=3100 \
    CHAOXING_STATE_DIR=/state \
    CHAOXING_AI_ENDPOINT=http://webai:3000/v1
EXPOSE 3100
CMD ["python", "-m", "backend"]
