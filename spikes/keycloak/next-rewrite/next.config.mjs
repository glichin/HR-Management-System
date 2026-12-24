const ms = Number(process.env.PROXY_TIMEOUT_MS || 0);

export default {
  output: "standalone",
  // Unset = Next.js default (30 s).
  experimental: ms ? { proxyTimeout: ms } : {},
};
