FROM python:3.12-slim
WORKDIR /app
COPY requirements-feed.txt .
RUN pip install --no-cache-dir -r requirements-feed.txt
RUN groupadd --gid 10001 truediv \
    && useradd --uid 10001 --gid truediv --no-create-home truediv \
    && install -d -o truediv -g truediv /app/.cache/prices \
    && command -v setpriv
COPY truediv/ ./truediv/
COPY overlay/package.json ./overlay/package.json
USER 10001:10001
ENTRYPOINT ["/bin/sh", "/app/truediv/price_container.sh"]
CMD ["python", "-m", "truediv.price_server"]
