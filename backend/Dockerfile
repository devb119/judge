FROM python:3.13-slim
WORKDIR /workspace/backend
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY pyproject.toml alembic.ini ./
COPY judge_api ./judge_api
RUN python -m pip install --no-cache-dir .

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "judge_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
