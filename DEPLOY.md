# Deploy (Ubuntu VPS, nginx + gunicorn)

```bash
apt update && apt install -y python3-venv python3-pip nginx git
git clone https://github.com/<USER>/<REPO>.git /var/www/estatepulse && cd /var/www/estatepulse
cp .env.example .env && nano .env      # fill SERVER_IP, secrets
python3 -c "import secrets;print(secrets.token_urlsafe(50))"   # -> DJANGO_SECRET_KEY
bash deploy/deploy.sh
cp deploy/estatepulse.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now estatepulse
cp deploy/estatepulse.nginx /etc/nginx/sites-available/estatepulse && ln -s /etc/nginx/sites-available/estatepulse /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
cp deploy/estatepulse.cron /etc/cron.d/estatepulse
venv/bin/python manage.py createsuperuser
ufw allow 8080/tcp   # if ufw is on
```
Open `http://SERVER_IP:8080`. Update later: `git pull && bash deploy/deploy.sh`.
Database is SQLite (`db.sqlite3`, backed up by the built-in backup job) - fine for a single small server.
WhatsApp webhook needs HTTPS: `https://<domain>/webhooks/whatsapp/` (Meta rejects plain HTTP/IP) - needs a domain + certbot, then set `DJANGO_HTTPS=1`.
