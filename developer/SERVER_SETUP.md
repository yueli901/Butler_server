# Server Setup Guide

For setting up Butler server on a fresh VPS (Ubuntu).

## 1. System Requirements

- Ubuntu 20.04+ (or any Linux with Python 3.11+, Docker, nginx)
- 4GB+ RAM recommended
- Domain name with DNS A record pointing to server IP

## 2. Install Dependencies

```bash
apt update && apt install -y python3 python3-pip python3-venv nginx certbot python3-certbot-nginx docker.io
```

## 3. Clone Repository

```bash
cd ~
git clone git@github.com:yueli901/Butler_server.git Butler
cd Butler
```

## 4. Python Environment

```bash
cd ~/Butler
python3 -m venv main_server/.venv
source main_server/.venv/bin/activate
pip install fastapi uvicorn python-multipart
```

## 5. Docker Sandbox

```bash
cd ~/Butler/sandbox
./build.sh
cd ~/Butler
```

## 6. Environment Variables

Add to `~/.profile` (after the `mesg n` line):

```bash
# Butler Server
export OPENAI_API_KEY="sk-proj-..."
export SMTP_HOST="smtp.office365.com"
export SMTP_PORT="587"
export SMTP_USER="yue.li@greybay.org"          # Login email (authenticates with SMTP server)
export SMTP_PASS="your-email-password"          # Email account password
export SMTP_FROM="Butler <noreply@greybay.org>" # Display name + alias (must be configured alias of SMTP_USER)

# Push notifications (APNs). Omit these to disable push — server still runs
# and the WebSocket path for real-time updates is unaffected.
export APNS_KEY_PATH="/home/ubuntu/Butler/secrets/AuthKey_ABC1234567.p8"
export APNS_KEY_ID="ABC1234567"                   # 10-char Key ID from Apple Developer
export APNS_TEAM_ID="XYZ9876543"                  # 10-char Team ID from Apple Developer
export APNS_BUNDLE_ID="org.greybay.butler"        # App bundle identifier
# export APNS_USE_SANDBOX="1"                     # Uncomment for TestFlight/dev builds
```

Then: `source ~/.profile`

**Notes:**
- `SMTP_USER` = the actual email account that authenticates with the SMTP server
- `SMTP_FROM` = the display name shown to recipients (can be an alias of SMTP_USER)
- `SMTP_HOST` = Microsoft 365 uses `smtp.office365.com`, Gmail uses `smtp.gmail.com`
- For Gmail: use an App Password (https://myaccount.google.com/apppasswords), not your regular password
- For Microsoft 365: enable SMTP AUTH in GoDaddy → Microsoft 365 → Manage → Advanced Settings

### APNs auth key (push notifications)

1. Sign in to the [Apple Developer portal](https://developer.apple.com/account).
2. **Certificates, Identifiers & Profiles → Keys → + (create)**.
3. Name: `Butler APNs`. Enable **Apple Push Notifications service (APNs)**. Continue → Register.
4. **Download the `.p8` file** (you can only download it once — keep a backup).
5. Note the **Key ID** (10 chars) shown on the same page.
6. Find the **Team ID** under the account membership details (or top-right of the developer portal).
7. Upload the `.p8` to the server, e.g. `~/Butler/secrets/AuthKey_<KeyID>.p8`, and set `APNS_KEY_PATH` to its full path.
8. Install the Python deps on the server:

   ```bash
   source main_server/.venv/bin/activate
   pip install PyJWT "httpx[http2]"
   ```

9. Restart the server and confirm push works by modifying a shared workspace from one account — the other members' devices should receive a banner within ~1 second.

`APNS_USE_SANDBOX="1"` is only needed when installing the app directly from Xcode to a device. Production / TestFlight installs always go through the production APNs gateway.

## 7. HTTPS (nginx + Let's Encrypt)

### DNS
Add A record: `api.greybay.org → <server-ip>`

### nginx config
```bash
cat > /etc/nginx/sites-available/butler << 'EOF'
server {
    listen 80;
    server_name api.greybay.org;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # WebSocket support
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_http_version 1.1;
        client_max_body_size 20M;
    }
}
EOF

ln -sf /etc/nginx/sites-available/butler /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl restart nginx
```

### SSL certificate
```bash
certbot --nginx -d api.greybay.org --non-interactive --agree-tos -m yue.li@greybay.org
```

### Verify
```bash
curl https://api.greybay.org/health
# Should return: {"status":"ok"}
```

## 8. Start the Server

```bash
source ~/.profile
cd ~/Butler
source main_server/.venv/bin/activate
nohup uvicorn server.api:app --host 127.0.0.1 --port 8000 &
```

**Important:** Bind to `127.0.0.1` (not `0.0.0.0`) so only nginx can reach it. Direct IP:8000 access is blocked.

### Verify
```bash
tail -5 nohup.out
# Should show: [startup] SMTP OK (...) and Uvicorn running
```

## 9. Updating the Server

```bash
cd ~/Butler
git pull
kill $(pgrep -f uvicorn)
source main_server/.venv/bin/activate
nohup uvicorn server.api:app --host 127.0.0.1 --port 8000 &
```

## 10. SSL Certificate Renewal

Certbot auto-renews via cron. Verify:
```bash
certbot renew --dry-run
```

## 11. Monitoring

```bash
# Server logs
tail -f ~/Butler/nohup.out

# Check if running
pgrep -f uvicorn

# Restart if crashed
kill $(pgrep -f uvicorn) 2>/dev/null
source ~/.profile
cd ~/Butler
source main_server/.venv/bin/activate
nohup uvicorn server.api:app --host 127.0.0.1 --port 8000 &
```

## 12. Data Locations

```
~/Butler/data/users.json              — user accounts
~/Butler/data/workspaces.json         — workspace metadata + members
~/Butler/data/workspaces/<ws_id>/     — workspace data (items.csv, shopping.csv, snapshots/)
~/Butler/runtime/requests/<req_id>/   — agent execution records + audit.json
```

## 13. Security Checklist

- [ ] HTTPS enabled (certbot)
- [ ] uvicorn bound to 127.0.0.1 (not 0.0.0.0)
- [ ] OPENAI_API_KEY set in ~/.profile (not in code)
- [ ] SMTP credentials set in ~/.profile (not in code)
- [ ] ~/.profile is chmod 600 (only root can read)
- [ ] Rate limiting enabled on auth endpoints (5/min/IP)
- [ ] Token expiry set (30 days sliding window)

```bash
# Lock down ~/.profile permissions
chmod 600 ~/.profile
```
