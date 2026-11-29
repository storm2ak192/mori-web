FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -U "yt-dlp[default]"
WORKDIR /app
COPY public ./public
COPY server ./server
ENV PORT=10000
EXPOSE 10000
CMD ["python3", "server/server.py"]
