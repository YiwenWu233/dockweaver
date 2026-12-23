FROM node:20-alpine
WORKDIR /app

COPY package*.json ./
RUN npm install --omit=dev && npm cache clean --force

COPY . .

RUN addgroup -S app && adduser -S app -G app && chown -R app:app /app

USER app

CMD ["node", "-e", "var moment = require('./lib/moment-strftime'); console.log(moment('2012-01-17T19:54:20').strftime('%Y-%m-%d'));"]