FROM node:22.14-alpine

ENV NODE_ENV=production \
    PORT=8443

WORKDIR /app

COPY package*.json ./
RUN npm ci --omit=dev && npm cache clean --force

COPY . .

RUN addgroup -S app && adduser -S app -G app \
    && mkdir -p /app/data /app/config /app/.db \
    && chown -R app:app /app

USER app

EXPOSE 8443

VOLUME ["/app/data", "/app/config", "/app/.db"]

CMD ["node", "./bin/solid", "start"]