#!/usr/bin/env bash
# Amazon EC2 User Data script (Amazon Linux 2023) for Svarna Heritage Flask App.
# Attach an IAM Instance Profile containing aws/iam-policy.json to the EC2 instance.
set -euo pipefail

dnf update -y
dnf install -y python3 python3-pip git

APP_DIR="/opt/svarna-heritage"
mkdir -p "${APP_DIR}"
cd "${APP_DIR}"

# Replace with your actual Git repository URL or upload the project archive via SCP/S3
# git clone https://github.com/YOUR_ORG/svarna-heritage.git .

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# Non-secret environment configuration (NEVER add AWS_ACCESS_KEY_ID or AWS_SECRET_ACCESS_KEY)
cat <<'EOF' > "${APP_DIR}/.env"
APP_MODE=aws
AWS_REGION=ap-south-1
SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:ACCOUNT_ID:svarna-heritage-notifications
DYNAMODB_USERS_TABLE=SvarnaUsers
DYNAMODB_JEWELRY_TABLE=SvarnaJewelry
DYNAMODB_WISHLISTS_TABLE=SvarnaWishlists
DYNAMODB_CARTS_TABLE=SvarnaCarts
DYNAMODB_COUPONS_TABLE=SvarnaCoupons
DYNAMODB_ORDERS_TABLE=SvarnaOrders
DYNAMODB_QUIZ_TABLE=SvarnaQuizAttempts
DYNAMODB_NOTIFICATIONS_TABLE=SvarnaNotifications
SECRET_KEY=$(openssl rand -hex 32)
EOF

cp "${APP_DIR}/aws/svarna-heritage.service" /etc/systemd/system/svarna-heritage.service
systemctl daemon-reload
systemctl enable --now svarna-heritage.service
