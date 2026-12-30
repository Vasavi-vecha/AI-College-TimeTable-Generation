FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir "psycopg[binary]~=3.2"

COPY load_datasets.py /app/load_datasets.py

CMD ["python", "load_datasets.py"]
