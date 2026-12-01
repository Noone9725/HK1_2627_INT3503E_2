# Stage 1 — Builder: cài đặt các gói phụ thuộc vào môi trường ảo riêng biệt
FROM python:3.12-slim AS build
WORKDIR /app
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Stage 2 — Runtime: image tối giản, gắn metadata GIT_SHA, chạy quyền non-root
FROM python:3.12-slim
ARG GIT_SHA=dev
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_SHA=${GIT_SHA}

COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY . .

USER 65532:65532
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"

CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:8000", "app:app"]
