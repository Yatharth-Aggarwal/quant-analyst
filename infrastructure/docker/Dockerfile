FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Asia/Kolkata
WORKDIR /app

COPY pyproject.toml README.md ./
COPY common ./common
COPY data_engine ./data_engine
COPY quant_engine ./quant_engine
COPY backtesting ./backtesting
COPY database ./database
COPY workers ./workers
COPY apps ./apps
COPY config ./config
COPY alembic.ini ./

RUN pip install --no-cache-dir -e ".[ml]"

CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
