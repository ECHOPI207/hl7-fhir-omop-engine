FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-dev.txt
COPY . .
RUN pip install --no-cache-dir --no-deps -e .
EXPOSE 2575
# Default: run the whole pipeline, then the tests.
# MLLP receiver instead: docker run -p 2575:2575 <image> python mllp.py serve --host 0.0.0.0 --db /tmp/ingestion.db
CMD ["sh", "-c", "python run_pipeline.py && python -m pytest"]
