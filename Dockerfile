FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install uv && uv sync --frozen
COPY . .
EXPOSE 8000
CMD ["uvicorn", "src.dpe.main:app", "--host", "0.0.0.0", "--port", "8000"]
