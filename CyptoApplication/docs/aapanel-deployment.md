# aaPanel deployment

The GitHub Actions workflow tests Python and JavaScript, then sends the exact
tested commit as a Git bundle over pinned SSH. Pushes to main deploy automatically.
Pull requests only run tests. The former cPanel deployment workflow is replaced.

## Server layout

- Repository: /www/supermind-portal/repository
- Application: /www/supermind-portal/repository/CyptoApplication
- Python environment: /www/supermind-portal/venv
- Private environment: /www/supermind-portal/shared/.env
- Persistent database: /www/supermind-portal/shared/portal.db
- Pre-deployment database backups: /www/supermind-portal/backups
- aaPanel project: Supermindlkf (Website > Python Project)
- Web process: one Uvicorn worker on 127.0.0.1:8000, managed by aaPanel
- Redis: system redis-server on loopback, database 1, memory fallback disabled
- Nginx: system service, configuration under /etc/nginx

The database is SQLite with one web/scheduler process, suitable for this initial
small-VPS deployment. Existing cPanel data is not automatically migrated. All
generated secrets remain on the VPS; bootstrap never overwrites an existing .env.
The generated operator login, password and PIN can be read by the server owner
from DEFAULT_OPERATOR_* in the private environment through aaPanel Files.
Visitors may also use Try Demo, which has virtual funds and no exchange keys.

## GitHub settings

Secrets: DEPLOY_HOST, DEPLOY_USER, DEPLOY_SSH_KEY, DEPLOY_KNOWN_HOSTS.
Variables: DEPLOY_PORT=22, DEPLOY_ENABLED=true.
Use a dedicated SSH key and pin the server host key. Never commit credentials.

The server must already have this repository cloned, its isolated venv with
requirements installed, Python 3.12, Redis, Nginx, Git and aaPanel.
The deployment helper registers the native Python project, using the already
prepared venv. It does not modify aaPanel's own source or Python environment.

Deployments stop the single app before changing code or packages, preserve
credentials and the database, and keep a database snapshot. If readiness fails,
the script restores the previous code and requirements. It never automatically
rewinds the database or places trades. A deliberately stopped existing project
is not restarted by CI. Inspect aaPanel's Python project logs on failure.

## Domain and HTTPS

Target: https://supermindlkf.in/
In the domain's one.com DNS control panel, set the A record @ to 107.174.64.155.
Point www there only if that hostname will also be configured.
Remove a conflicting real AAAA record unless the VPS IPv6 address is configured.
Verify authoritative DNS before requesting the main-domain certificate.

Nginx uses deploy/nginx.conf and deploy/portal-proxy.conf. While DNS is pending,
the independent temporary HTTPS preview is https://supermindlkf.107-174-64-155.sslip.io/.
Its certificate is separate from the main domain and the script application.
The existing script project and repository are not modified. Secure cookies remain enabled.
The reverse proxy preserves the host including the preview port for same-origin
request checks and supports WebSocket upgrades. Source files are not served.

After DNS points to the VPS:
    certbot --nginx -d supermindlkf.in --redirect

Certbot manages the resulting live TLS configuration and renewal. Do not overwrite
that live file with the plain-HTTP template after certificates are installed.
CI restarts the application only; it does not overwrite Nginx configuration.

## Exchange access

No live exchange keys are copied from another app. Add your own account through
the portal, whitelist 107.174.64.155 for its Niyam API key, and check connection
permissions. New seeded trading configurations are dry-run and bot-disabled.
Deployment readiness verifies the database, shared Redis and fresh scheduler
heartbeat; it does not certify external exchange access or enable live orders.