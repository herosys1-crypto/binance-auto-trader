FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /app/requirements.txt

# 🧺 Fix 603: 계산용 numpy 는 따로 한 층 — requirements.txt 를 건드리지 않아 위 층(다른 라이브러리 버전)이 다시 설치되지 않는다
COPY requirements-calc.txt /app/requirements-calc.txt
RUN pip install --no-cache-dir -r /app/requirements-calc.txt

COPY . /app

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
