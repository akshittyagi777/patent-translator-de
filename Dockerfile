# CPU image. Model weights are baked in at build time so the running container
# needs NO outbound network access (run it with --network none or in a private subnet).
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy HF_HOME=/opt/hf
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
# CPU-only torch wheel (the default Linux wheel pulls ~2 GB of CUDA libraries)
RUN uv venv && uv pip install torch --index-url https://download.pytorch.org/whl/cpu \
    && uv pip install .

ARG MARIAN_MODEL=Helsinki-NLP/opus-mt-en-de
ENV PATENT_DE_MARIAN_MODEL=${MARIAN_MODEL}
RUN .venv/bin/python -c "from transformers import MarianMTModel, MarianTokenizer as T; import os; m=os.environ['PATENT_DE_MARIAN_MODEL']; T.from_pretrained(m); MarianMTModel.from_pretrained(m)"

# From here on: never contact Hugging Face.
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
RUN useradd -m app && chown -R app /opt/hf
USER app
EXPOSE 8080
CMD [".venv/bin/patent-de", "serve", "--host", "0.0.0.0", "--port", "8080"]
