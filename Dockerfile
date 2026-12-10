FROM python:3.13-slim
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py LICENSE THIRD_PARTY_LICENSES.md ./
COPY licenses/ licenses/
COPY templates/ templates/
COPY output/pdf/cloneardo_pipeline.svg output/pdf/
COPY static/ static/
COPY test_data/ test_data/

USER 65534:65534
EXPOSE 8080
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--timeout", "360", "app:app"]
