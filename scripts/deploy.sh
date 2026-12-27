#!/usr/bin/env bash

set -eo pipefail

if [ $# -lt 1 ]; then
  echo "Usage: $0 branch"
  exit 1
fi

DEPLOY_BRANCH=$1
MRTALLYMAN="sudo -sHu mrtallyman"

if ! dpkg -s mysql-server > /dev/null; then
  sudo apt update -y
  sudo apt install -y mysql-server mysql-client
fi

cd ~mrtallyman

if [ ! -e mrtallyman ]; then
  $MRTALLYMAN git clone git@github.com:datashaman/mrtallyman.git
fi

cd mrtallyman

sudo chown -R mrtallyman:mrtallyman .

$MRTALLYMAN git fetch
$MRTALLYMAN git checkout "origin/$DEPLOY_BRANCH"

if ! dpkg -s python3 > /dev/null; then
  sudo apt install python3 pip3-python
fi

if ! dpkg -s virtualenvwrapper > /dev/null; then
  sudo apt install virtualenvwrapper
fi

if [ ! -e ~mrtallyman/.virtualenvs/mrtallyman ]; then
  $MRTALLYMAN bash -c "source /etc/bash_completion.d/virtualenvwrapper && mkvirtualenv -p /usr/bin/python3 mrtallyman"
fi

$MRTALLYMAN bash -c "source /etc/bash_completion.d/virtualenvwrapper && workon mrtallyman && pip install -r requirements-frozen.txt"

python=~mrtallyman/.virtualenvs/mrtallyman/bin/python
if [ ! -e .env ]; then
  sudo -Hu mrtallyman "$python" -c '
from getpass import getpass
from pathlib import Path
from dotenv import set_key

values = {}
for key in ("GOOGLE_ANALYTICS_ID", "MYSQL_HOST", "MYSQL_PORT", "MYSQL_DATABASE", "MYSQL_USER",
            "MYSQL_PASSWORD", "SLACK_API_TOKEN", "SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET", "SLACK_SIGNING_SECRET"):
    prompt = getpass if key.endswith(("TOKEN", "SECRET", "PASSWORD")) else input
    values[key] = prompt(key + ": ")
Path(".env").touch(mode=0o600, exist_ok=False)
for key, value in values.items():
    set_key(".env", key, value)
'
fi

# Read only database settings, without executing the application .env as shell code.
settings=$(sudo -Hu mrtallyman "$python" -c '
from dotenv import dotenv_values
env = dotenv_values(".env")
for key in ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_DATABASE", "MYSQL_USER"):
    print(env[key])
print(env["MYSQL_PASSWORD"].encode().hex())
')
mapfile -t mysql_settings <<< "$settings"
db=${mysql_settings[2]}
user=${mysql_settings[3]}
[[ ${#mysql_settings[@]} == 5 && ${mysql_settings[4]} =~ ^[0-9a-f]+$ ]] || exit 1
[[ "$db" =~ ^[a-zA-Z0-9_]{1,50}$ && "$user" =~ ^[a-zA-Z0-9_.-]+$ ]] || exit 1
if [[ ${mysql_settings[0]} =~ ^(localhost|127\.0\.0\.1)$ && ${mysql_settings[1]} == 3306 ]]; then
  grant_db=${db//_/\\_}
  existing=$(sudo mysql -Nse "SELECT SCHEMA_NAME FROM information_schema.schemata WHERE SCHEMA_NAME='${db}_restore_check'")
  if [[ -n $existing ]]; then
    echo "Restore check database already exists. Inspect it before deploying." >&2
    exit 1
  fi
  sudo mysql <<SQL
CREATE DATABASE IF NOT EXISTS \`$db\`;
SET @password = CONVERT(UNHEX('${mysql_settings[4]}') USING utf8mb4);
SET @create_user = CONCAT('CREATE USER IF NOT EXISTS ''$user''@''localhost'' IDENTIFIED BY ', QUOTE(@password));
PREPARE create_user FROM @create_user;
EXECUTE create_user;
GRANT ALL PRIVILEGES ON \`$grant_db\`.* TO '$user'@'localhost';
GRANT ALL PRIVILEGES ON \`${grant_db}\_restore\_check\`.* TO '$user'@'localhost';
SQL
fi

sudo -Hu mrtallyman "$python" -m mrtallyman.maintenance --migrate
sudo apt install -y cron
sudo install -m 0644 etc/mrtallyman-backup /etc/cron.d/mrtallyman-backup
sudo systemctl enable --now cron

if ! dpkg -s nginx > /dev/null; then
  sudo apt install nginx
fi

if [ -e /etc/nginx/sites-enabled/default ]; then
  sudo rm -f /etc/nginx/sites-enabled/default
fi

if [ ! -e /etc/nginx/sites-enabled/mrtallyman.conf ]; then
  sudo ln -sf ~mrtallyman/mrtallyman/etc/nginx.conf /etc/nginx/sites-available/mrtallyman.conf
  sudo ln -sf /etc/nginx/sites-available/mrtallyman.conf /etc/nginx/sites-enabled/mrtallyman.conf
  sudo /etc/init.d/nginx restart
fi

if [ ! -e /etc/systemd/system/mrtallyman.service ]; then
  sudo ln -sf ~mrtallyman/mrtallyman/etc/mrtallyman.service /etc/systemd/system/mrtallyman.service
  sudo systemctl daemon-reload
  sudo systemctl enable mrtallyman.service
  sudo systemctl restart mrtallyman.service
fi
