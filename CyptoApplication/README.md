# Niyam Exchange Automated Crypto Trading Web Portal

Production-ready internal multi-account crypto trading terminal (Groww-inspired UI) built with **FastAPI**, **APScheduler**, **Redis**, and **SQLAlchemy**, implementing the exact 4-stage Niyam Algo Trading Bot pipeline across **12–20 accounts** with a full **Analytics Dashboard & Bar Graphs**.

## Quick Start (Local / Development)

```bash
cd CyptoApplication
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Open `http://127.0.0.1:8000/login` in your browser:
- **Email / Mobile:** `trader@niyam.internal` (or `9999999999`)
- **Password:** `ChangeMeStrong!2026` *(change in `.env` before production)*
- **4-Digit Trading PIN:** `1234` *(update via `/api/auth/update-pin` or `.env`)*

To preview all **12 accounts** and **Bar Graphs** immediately, go to **Accounts → Populate 12 Dry-Run Accounts**.

---

## Linux VPS (KVM 2) Production Deployment

### Option A: Docker Compose (Recommended)
1. Provision Ubuntu 24.04 VPS and whitelist its static outbound IPv4 on Niyam Exchange for all 12–20 accounts.
2. Clone/copy `CyptoApplication` to `/opt/niyam-portal`.
3. Create `.env` from `.env.example` and generate strong secrets:
   ```bash
   python3 -c "import secrets; print('JWT_SECRET_KEY=' + secrets.token_hex(32))"
   python3 -c "from cryptography.fernet import Fernet; print('ENCRYPTION_MASTER_KEY=' + Fernet.generate_key().decode())"
   ```
4. Launch Postgres, Redis, and FastAPI (`--workers 1` ensures single-leader APScheduler):
   ```bash
   docker compose up -d --build
   ```
5. Put Nginx + Certbot TLS in front of `127.0.0.1:8000` with WebSocket upgrade headers (`/ws`).

### Nginx Reverse Proxy Snippet (`/etc/nginx/sites-available/niyam`)
```nginx
server {
    listen 80;
    server_name trading.yourdomain.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```
Then enable HTTPS: `sudo certbot --nginx -d trading.yourdomain.com`.

---

## Running Tests
```bash
pytest -v
```
