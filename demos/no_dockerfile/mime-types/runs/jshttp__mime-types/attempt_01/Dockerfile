FROM node:20-alpine

ENV NODE_ENV=production

WORKDIR /app

# Copy dependency manifests first for better layer caching
COPY package*.json ./

# Install only production dependencies (fallback to npm install if no lockfile)
RUN npm ci --omit=dev --no-audit --no-fund \
    || npm install --omit=dev --no-audit --no-fund \
    && npm cache clean --force

# Copy library source files (package.json already present from earlier layer)
COPY index.js mimeScore.js ./

# Create non-root user and grant ownership of the app directory
RUN addgroup -S app && adduser -S app -G app && chown -R app:app /app

USER app

# Verify that the entry module loads correctly in the built image
RUN node -e "const m = require('./'); if (m.lookup('file.json') !== 'application/json') process.exit(1)"

# This is a library package with no server/CLI; default to the Node REPL
CMD ["node"]