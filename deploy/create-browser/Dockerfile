FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'playwright>=1.51,<2'
COPY runner.py /runner.py
RUN useradd --create-home --uid 1000 pwuser && install -d -o pwuser -g pwuser /create-browser
USER pwuser
CMD ["python", "/runner.py"]
