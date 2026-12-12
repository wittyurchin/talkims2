# Production web: the built React app served by Caddy, which also terminates HTTPS
# and proxies /api to the api container (see deploy/Caddyfile).
FROM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM caddy:2
COPY --from=build /app/dist /srv
