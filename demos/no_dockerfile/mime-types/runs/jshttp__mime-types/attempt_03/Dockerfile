FROM node:20-alpine
WORKDIR /app
COPY package*.json ./
RUN npm install && npm cache clean --force
COPY index.js mimeScore.js ./
COPY test ./test
RUN addgroup -S app && adduser -S app -G app && chown -R app:app /app
USER app
CMD ["node", "-e", "const mime = require('./'); if (mime.lookup('json') !== 'application/json') process.exit(1)"]