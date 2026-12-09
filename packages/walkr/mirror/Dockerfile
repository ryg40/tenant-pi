# Build from the package directory: docker build -f mirror/Dockerfile -t walkr-mirror .
# The mirror server uses only Node itself. The first stage builds the optional app page (walkr build: npm ci in app/
# and a SvelteKit build); when that build fails, the image has no build and serves the classic page.
FROM node:24-alpine AS app
WORKDIR /app
COPY package.json LICENSE ./
COPY src ./src
COPY app ./app
RUN mkdir -p app/build && (node src/cli.js build || echo "walkr mirror: no app build; the image serves the classic page")

FROM node:24-alpine
WORKDIR /app
COPY package.json LICENSE ./
COPY src ./src
COPY mirror ./mirror
# The server checks the build against the source hash of app/ and the page code in src/, so the image keeps the source.
COPY app ./app
COPY --from=app --chown=node:node /app/app/build ./app/build
USER node
ENV HUMAN_REVIEW_BIND=0.0.0.0 HUMAN_REVIEW_PORT=3000 HUMAN_REVIEW_COMPARE_ROOT=/mirror HUMAN_REVIEW_APP=1
EXPOSE 3000
CMD ["node", "mirror/server.js"]
