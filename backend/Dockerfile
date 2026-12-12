# One image, two process roles (same codebase):
#   api:          uvicorn talkims.main:app
#   agent-worker: python -m talkims.agent_worker start
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first for layer caching.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev
# Database migrations (run by the compose `migrate` service: alembic upgrade head).
COPY alembic.ini ./
COPY migrations ./migrations
# Speaker-recognition model (WeSpeaker ResNet34, 26 MB) for talkims.voiceid.
ADD --chmod=644 https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx models/speaker.onnx
# ADD --chmod also applies to the new models/ folder; the non-root user must be able to enter it.
RUN chmod 755 models

# Pre-download plugin model files (Silero VAD) so jobs start without network fetches.
RUN python -m livekit.agents download-files

RUN useradd --create-home --uid 10001 talkims
USER talkims

EXPOSE 8000
CMD ["uvicorn", "talkims.main:app", "--host", "0.0.0.0", "--port", "8000"]
