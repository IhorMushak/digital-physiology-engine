# Digital Physiology Engine — Production Deployment Runbook

## Prerequisites

1. **DNS**: Point your domain (A record) to the VPS IP
2. **Firewall**: Allow ports 80, 443 (Caddy will handle HTTPS)
3. **Docker & Docker Compose**: Installed on the server
4. **.env file**: Create with production settings (see below)

## Deployment Steps

1. **Clone the repository** on your VPS:
   ```bash
   git clone <repo-url>
   cd digital-physiology-engine
   ```

2. **Create production .env**:
   ```bash
   cp .env.example .env
   # Edit .env with your settings:
   #   APP_ENV=production
   #   DPE_API_KEY=<your-secure-api-key>  # Required for POST /alerts/test
   #   DOMAIN=your.domain.com
   ```

3. **Deploy the stack**:
   ```bash
   docker compose -f deploy/docker-compose.prod.yml up -d
   ```

4. **Verify HTTPS and WSS**:
   ```bash
   # Check HTTPS
   curl -sk https://your.domain.com/health | jq
   
   # Check WSS (WebSocket Secure)
   echo '{"type":"ping"}' | wscat -c wss://your.domain.com/ws/vital_signs
   ```

## Configuration Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `DOMAIN` | No (auto: localhost) | `localhost` | Caddy domain for TLS |
| `DPE_API_KEY` | Recommended | empty | API authentication key |
| `APP_ENV` | Yes (prod) | `development` | Environment override |
| `DPE_DB_PATH` | No | `data/dpe.db` | SQLite path |

## Services

| Service | Image | Ports | Internal IP |
|---------|-------|-------|-------------|
| `app` | Built from Dockerfile | none (exposed 8000) | 172.30.0.3 |
| `caddy` | caddy:2-alpine | 80, 443 (+443/udp) | 172.30.0.2 |

## Stop/Rotate

```bash
docker compose -f deploy/docker-compose.prod.yml down
docker compose -f deploy/docker-compose.prod.yml up -d
```

## Notes

- **Caddy auto-HTTPS**: Uses Let's Encrypt for certificate management
- **HTTP/3 support**: Enabled via UDP 443 listener
- **Rate limiting**: Not implemented at Caddy level (per design); consider app-level implementation or future Caddy plugin
- **Static file serving**: `/static/` is served by the FastAPI app, Caddy proxies all requests to app service