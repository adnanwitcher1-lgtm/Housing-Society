#!/usr/bin/env bash
# Run on the server as root:  bash deploy/deploy.sh   (first time AND for every update)
set -euo pipefail
APP=/var/www/estatepulse
cd "$APP"
[ -f .env ] || { echo "Create .env first (cp .env.example .env && nano .env)"; exit 1; }
[ -d venv ] || python3 -m venv venv
venv/bin/pip install -q -r requirements.txt
mkdir -p logs backups media
venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py collectstatic --noinput
chown -R www-data:www-data "$APP"
chmod 600 .env
systemctl restart estatepulse
echo "Done. Check: systemctl status estatepulse"
