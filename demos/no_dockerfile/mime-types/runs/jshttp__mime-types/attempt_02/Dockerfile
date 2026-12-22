FROM node:20-alpine

ENV NODE_ENV=production

WORKDIR /app

# Copy dependency manifests first for better layer caching
COPY package*.json ./

# Install dependencies including devDependencies (tests require mocha)
RUN (npm ci --include=dev --no-audit --no-fund \
    || npm install --include=dev --no-audit --no-fund) \
    && npm cache clean --force

# Copy library source files and test suite
COPY index.js mimeScore.js ./
COPY test ./test

# Create non-root user and grant ownership of the app directory
RUN addgroup -S app && adduser -S app -G app && chown -R app:app /app

USER app

# Verify that the entry module loads correctly in the built image
RUN node -e "const m = require('./'); if (m.lookup('file.json') !== 'application/json') process.exit(1)"

# This is a library package with no server/CLI; default to the Node REPL
CMD ["node"]