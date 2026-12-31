# The models are the same files for every processor, so they are made once, on the machine that builds
FROM --platform=$BUILDPLATFORM python:3.13-slim-trixie AS models
COPY requirements.txt requirements-build.txt /
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r /requirements.txt -r /requirements-build.txt
WORKDIR /app
COPY models ./models
COPY get_models.py ./
RUN python get_models.py anime

FROM python:3.13-slim-trixie
COPY requirements.txt requirements-anime.txt /
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r /requirements.txt -r /requirements-anime.txt \
    && install -d -o 10791 -g 10791 -m 700 /data
WORKDIR /app
COPY --from=models /app/models ./models
COPY *.py LICENSE ./
# No picture bigger than this is ever unpacked, whatever its first bytes say.
# Without MALLOC_ARENA_MAX every thread keeps memory of its own, and the server takes a third more.
# Without ORT_DISABLE_TELEMETRY onnxruntime, which looks at the drawn faces, tells its maker what it does.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OPENCV_IO_MAX_IMAGE_PIXELS=120000000 OPENCV_LOG_LEVEL=ERROR \
    MALLOC_ARENA_MAX=2 ORT_DISABLE_TELEMETRY=1 ANIME=1 DATA=/data
USER 10791:10791
VOLUME /data
EXPOSE 8791
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8791/health', timeout=8)"]
CMD ["python", "server.py"]
