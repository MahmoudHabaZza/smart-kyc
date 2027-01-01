# syntax=docker/dockerfile:1

# Multi-stage build for Next.js standalone output. No secrets are baked in.
# Build-time env (ARG) vs runtime env (docker run -e):
#   - Build-time ARG: NEXT_PUBLIC_DEFAULT_LOCALE, NEXT_PUBLIC_DEMO_BANK (legacy
#     NEXT_PUBLIC flag inlined into bundles) and PLATFORM_API_URL (used by
#     next.config rewrites and written into routes-manifest.json during
#     `next build`). Prefer runtime DEMO_BANK_ENABLED to toggle demo bank.
#   - Runtime env (`docker run -e ...`): MOCK_BANK_URL, DEMO_BANK_RETURN_URL,
#     DEMO_BANK_ENABLED and DEMO_BANK_ALLOW_PRODUCTION are read at request time
#     by server code and are never set in this image. Demo bank is off by default;
#     production requires both DEMO_BANK_ENABLED=true and DEMO_BANK_ALLOW_PRODUCTION=true.

FROM node:24-bookworm-slim AS deps
WORKDIR /app
COPY package.json package-lock.json ./
# The lockfile contains a Windows-only @next/swc package as a required dep (added
# for local Windows dev). Make it optional for the Linux container build only.
RUN node -e "const fs=require('fs');const p=JSON.parse(fs.readFileSync('package.json'));const v=p.dependencies&&p.dependencies['@next/swc-win32-x64-msvc'];if(v){delete p.dependencies['@next/swc-win32-x64-msvc'];(p.optionalDependencies=p.optionalDependencies||{})['@next/swc-win32-x64-msvc']=v;fs.writeFileSync('package.json',JSON.stringify(p,null,2)+'\n');}const l=JSON.parse(fs.readFileSync('package-lock.json'));const root=l.packages&&l.packages[''];if(root&&root.dependencies&&root.dependencies['@next/swc-win32-x64-msvc']){const vv=root.dependencies['@next/swc-win32-x64-msvc'];delete root.dependencies['@next/swc-win32-x64-msvc'];(root.optionalDependencies=root.optionalDependencies||{})['@next/swc-win32-x64-msvc']=vv;}const win=l.packages&&l.packages['node_modules/@next/swc-win32-x64-msvc'];if(win){win.optional=true;}fs.writeFileSync('package-lock.json',JSON.stringify(l,null,2)+'\n');"
RUN npm ci --no-audit --no-fund

FROM node:24-bookworm-slim AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .

ARG NEXT_PUBLIC_DEFAULT_LOCALE=ar
ARG NEXT_PUBLIC_DEMO_BANK=false
ARG PLATFORM_API_URL=http://127.0.0.1:8000
ENV NEXT_PUBLIC_DEFAULT_LOCALE=${NEXT_PUBLIC_DEFAULT_LOCALE} \
    NEXT_PUBLIC_DEMO_BANK=${NEXT_PUBLIC_DEMO_BANK} \
    PLATFORM_API_URL=${PLATFORM_API_URL}

# Next.js sets NODE_ENV=production itself during `next build`.
RUN npm run build

FROM node:24-bookworm-slim AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN groupadd --system --gid 1001 nodejs \
    && useradd --system --uid 1001 --gid nodejs --home-dir /app nextjs

COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
RUN mkdir -p /app/public && chown nextjs:nodejs /app/public

USER nextjs
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD node -e "fetch('http://127.0.0.1:'+(process.env.PORT||'3000')+'/api/health').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))"

CMD ["node", "server.js"]
