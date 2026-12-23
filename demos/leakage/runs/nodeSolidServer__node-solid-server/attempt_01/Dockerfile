FROM node:22.14-alpine

WORKDIR /app

ENV NODE_ENV=production

COPY package*.json ./
RUN npm ci --omit=dev && npm cache clean --force

COPY . .

RUN addgroup -S solid && adduser -S solid -G solid \
    && mkdir -p /app/data /app/config /app/.db \
    && chown -R solid:solid /app

USER solid

VOLUME ["/app/data", "/app/config", "/app/.db"]

EXPOSE 8443

CMD ["node", "./bin/solid", "start"]