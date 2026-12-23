FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /ui
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33
WORKDIR /ui
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000 \
    RESULTS_DIR=/results
# The server needs only node: package managers would be one more thing to patch and to misuse.
# busybox: CVE-2026-124747 is fixed in Alpine but not yet in this base image. The version is
# not pinned because Alpine removes old packages, so a pin would soon break the build.
# hadolint ignore=DL3018
RUN apk add --no-cache --upgrade busybox busybox-binsh ssl_client \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /opt/yarn* \
    && adduser -D -H -u 10006 ui
COPY --from=build /ui/.next/standalone ./
COPY --from=build /ui/.next/static ./.next/static
USER 10006
EXPOSE 3000
HEALTHCHECK --interval=3s --timeout=3s --retries=20 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/icon.svg').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "server.js"]
