# Microsoft's Playwright image: real Chromium, same version as web/package.json.
FROM mcr.microsoft.com/playwright:v1.65.2-noble@sha256:d25b33f3d4d72b7cdc149823ebe8ced8df5d9cd2ceb543cfc92e1bfac071d2e5
WORKDIR /runner
COPY package.json package-lock.json ./
RUN npm ci
# The app's own hashing code, unmodified, from the v1.0.1 tag.
COPY --from=v101 src/auth/password.ts ./v1.0.1/password.ts
ENV NODE_OPTIONS=--conditions=react-server
CMD ["sleep", "infinity"]
