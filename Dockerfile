FROM python:3.12-slim
WORKDIR /app
COPY requirements-feed.txt .
RUN pip install --no-cache-dir -r requirements-feed.txt
COPY truediv/ ./truediv/
COPY overlay/package.json ./overlay/package.json
CMD ["python", "-m", "truediv.price_server"]
