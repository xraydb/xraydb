FROM python:3.13-slim-trixie
COPY requirements.txt /
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r /requirements.txt \
    && install -d -o 10791 -g 10791 -m 700 /data
WORKDIR /app
COPY models ./models
COPY get_models.py ./
RUN python get_models.py
COPY *.py LICENSE ./
# No picture bigger than this is ever unpacked, whatever its first bytes say.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OPENCV_IO_MAX_IMAGE_PIXELS=120000000 OPENCV_LOG_LEVEL=ERROR DATA=/data
USER 10791:10791
VOLUME /data
EXPOSE 8791
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8791/health', timeout=8)"]
CMD ["python", "server.py"]
