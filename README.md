# Svarna Heritage — South Indian Wedding Jewelry Online

**Explore, Wishlist, and Shop (Flask · Amazon EC2 · DynamoDB · IAM · SNS)**

## 1. Project Overview

**Svarna Heritage** is a full-stack e-commerce and heritage discovery web application built for South Indian bridal jewelry — celebrating Tamil Nadu, Kerala, Andhra Pradesh, and Karnataka craftsmanship (Temple Harams, Kasu Malas, Manga Malas, Oddiyanams, Jhumkas, Palakka Malas, Vanki armlets, Mullamottu necklaces, Bottu Malas, Nethichutti sets, and Kemp Kadas).

The application operates cleanly in two modes:
- **AWS Mode (`APP_MODE=aws`)** — Uses **Amazon DynamoDB** for persistent data storage and **Amazon SNS** for event notifications via **Boto3**, authenticating through an **AWS IAM Role & EC2 Instance Profile** (no hardcoded credentials).
- **Local Demo Mode (`APP_MODE=local` or automatic fallback in `auto`)** — Runs out of the box using a thread-safe persistent JSON datastore at `instance/demo_data.json` with local SNS simulation logging.

## 2. Problem Statement

Customers seeking South Indian bridal jewelry often cannot browse a complete curated collection online, save favourites, or learn about traditional motifs before purchasing. Small jewelry shops also struggle to run an online store that keeps customer profiles, wishlists, coupons, and orders secure in one place while rewarding visitor engagement.

Svarna Heritage solves this with a Flask web application deployable on Amazon EC2 using DynamoDB, IAM least-privilege roles, and SNS notifications — enabling customers to explore authentic jewelry stories, manage wishlists and carts, earn coupons through a Heritage Quiz, and complete checkout with discounts applied.

## 3. Key Features

- **Curated Bridal Catalog:** Filter by South Indian tradition (Tamil Nadu, Kerala, Andhra Pradesh, Karnataka), category, ceremony occasion (Muhurtham, Reception, Engagement, Sangeet), keyword search, and sort order.
- **Heritage Storytelling Pages:** Dedicated detail views showing regional history, motif symbolism, 22K gold purity, weight in grams, stone craftsmanship, and care guidance.
- **Persistent Bridal Wishlist:** Save favourites, toggle price-drop/low-stock alerts, remove items, or move directly into the shopping bag. Works for guests and automatically merges on login/register.
- **Interactive Shopping Cart & Pricing Engine:** Live quantity steppers with stock validation, coupon application (`BRIDALWELCOME` or quiz-earned coupons), 3% Indian gold jewelry GST calculation, and complimentary insured shipping above ₹75,000.
- **Heritage Jewelry Quiz & Rewards:** 5 randomized authentic questions per attempt drawn from a 12-question bank. Server-side grading awards unique single-use coupon codes (`HERITAGE20-XXXX`, `HERITAGE15-XXXX`, `HERITAGE10-XXXX`, `WELCOME5-XXXX`), displays cultural explanations, and triggers an SNS alert.
- **Insured Bridal Checkout & Order Tracking:** Complete shipping form, payment method selector, ceremony date, gift note, automatic inventory decrement, coupon redemption, printable order confirmation with 5-stage tracking stepper, and SNS confirmation receipt.
- **Customer Account Portal:** Password-hashed authentication (`Werkzeug`), guest-to-user wishlist/cart/coupon sync, order history, earned coupons table, and personal SNS notification inbox.
- **Store Admin Console:** Protected owner dashboard with revenue KPIs, full **Jewelry Inventory CRUD**, order fulfillment status management (triggers SNS updates), promo coupon creation/deletion, and live SNS notification monitoring + test trigger.

## 4. Technology Stack

| Layer | Technology |
|-------|------------|
| Backend | Python 3.12, Flask 3.1, Gunicorn 23 |
| AWS SDK | Boto3 / Botocore (default credential provider chain) |
| Frontend | HTML5, CSS3 (responsive luxury editorial UI), Vanilla JS |
| Database | Amazon DynamoDB (Local Demo: `instance/demo_data.json`) |
| Hosting | Amazon EC2 (Amazon Linux 2023 + systemd) |
| Security & Access | AWS IAM Roles & EC2 Instance Profile (least privilege) |
| Notifications | Amazon SNS (Local Demo: simulated notification log) |

## 5. Project Folder Structure

```text
AWS INNOVATORS/
├── app.py                          # Single-file Flask backend, DynamoDB/SNS & Local Demo Mode
├── requirements.txt                # Python dependencies
├── README.md                       # Complete setup, architecture & AWS deployment guide
├── .gitignore
├── .env.example                    # Non-secret environment variable template
├── aws/
│   ├── iam-policy.json             # Least-privilege IAM policy for EC2 instance profile
│   ├── create-dynamodb-tables.sh   # AWS CLI script to create DynamoDB tables & SNS topic
│   ├── ec2-user-data.sh            # Amazon Linux 2023 EC2 bootstrap script
│   └── svarna-heritage.service     # systemd service unit running Gunicorn
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── catalog.html
│   ├── jewelry_detail.html
│   ├── wishlist.html
│   ├── cart.html
│   ├── checkout.html
│   ├── order_confirmation.html
│   ├── quiz.html
│   ├── account.html
│   └── admin.html
├── static/
│   ├── css/
│   │   └── style.css
│   ├── js/
│   │   └── script.js
│   └── images/                     # Real editorial photos (.jpg) + heirloom motif SVGs (.svg)
└── instance/
    └── demo_data.json              # Persistent Local Demo Mode storage (auto-seeded)
```

## 6. Application Architecture

```text
[ Customer / Admin Browser ]
             │ HTTPS / HTTP
             ▼
[ Amazon EC2 (Gunicorn + Flask app.py) ]
     │ Attached IAM Instance Profile (No Hardcoded Keys!)
     ├──► [ Amazon DynamoDB ]  (Users, Jewelry, Wishlists, Carts, Coupons, Orders, QuizAttempts, Notifications)
     └──► [ Amazon SNS Topic ] (ORDER_PLACED, ORDER_STATUS_UPDATED, COUPON_EARNED, LOW_STOCK_ALERT)
```

## 7. DynamoDB Table Design

| Table Name (Env Var) | Partition Key | Sort Key | Global Secondary Index | Purpose |
|----------------------|---------------|----------|------------------------|---------|
| `SvarnaUsers` (`DYNAMODB_USERS_TABLE`) | `user_id` (S) | — | `email-index` (PK: `email`) | Customer & admin accounts |
| `SvarnaJewelry` (`DYNAMODB_JEWELRY_TABLE`) | `item_id` (S) | — | — | Bridal catalog, stories, stock |
| `SvarnaWishlists` (`DYNAMODB_WISHLISTS_TABLE`) | `owner_id` (S) | `item_id` (S) | — | Saved favourites & alerts |
| `SvarnaCarts` (`DYNAMODB_CARTS_TABLE`) | `owner_id` (S) | `item_id` (S) | — | Active shopping bag items |
| `SvarnaCoupons` (`DYNAMODB_COUPONS_TABLE`) | `coupon_code` (S) | — | — | Quiz-earned & promo coupons |
| `SvarnaOrders` (`DYNAMODB_ORDERS_TABLE`) | `owner_id` (S) | `order_id` (S) | `order_id-index` (PK: `order_id`) | Orders & checkout receipts |
| `SvarnaQuizAttempts` (`DYNAMODB_QUIZ_TABLE`) | `owner_id` (S) | `attempt_id` (S) | — | Heritage quiz score history |
| `SvarnaNotifications` (`DYNAMODB_NOTIFICATIONS_TABLE`) | `notification_id` (S) | — | — | SNS publish & simulation logs |

Create all tables and the SNS topic using:

```bash
chmod +x aws/create-dynamodb-tables.sh
AWS_REGION=ap-south-1 ./aws/create-dynamodb-tables.sh
```

## 8. IAM Role & Permission Requirements

1. Create an IAM Policy named `SvarnaHeritageEC2Policy` using [`aws/iam-policy.json`](aws/iam-policy.json) (replace `ACCOUNT_ID` and region if different).
2. Create an IAM Role for **EC2** (e.g., `SvarnaHeritageEC2Role`) and attach `SvarnaHeritageEC2Policy`.
3. Attach `SvarnaHeritageEC2Role` as the **IAM Instance Profile** of your EC2 instance.
4. **Security Rule:** Never place `AWS_ACCESS_KEY_ID` or `AWS_SECRET_ACCESS_KEY` inside `.env`, `app.py`, or frontend files. Boto3 automatically retrieves temporary rotated credentials from the EC2 Instance Metadata Service (IMDSv2).

## 9. Amazon SNS Topic Configuration

Event notifications published by `app.py`:
- `ORDER_PLACED` — Order confirmation receipt with savings and total INR.
- `ORDER_STATUS_UPDATED` — Sent when the store owner updates order status.
- `COUPON_EARNED` — Issued immediately after completing the Heritage Quiz.
- `LOW_STOCK_ALERT` — Triggered when an item's stock falls to `≤ 2`.
- `WELCOME_CUSTOMER` — Sent on new customer registration.
- `TEST_NOTIFICATION` — Admin test button to verify live SNS publishing.

Subscribe your store owner email:
```bash
aws sns subscribe \
  --region ap-south-1 \
  --topic-arn arn:aws:sns:ap-south-1:ACCOUNT_ID:svarna-heritage-notifications \
  --protocol email \
  --notification-endpoint owner@svarnaheritage.in
```

## 10. Local Installation Instructions (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 11. Running the Application Locally

```powershell
.\.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:5000** in your browser.

### Demo Accounts (Seeded Automatically)
- **Store Admin:** `admin@svarnaheritage.in` / `Heritage@2026`
- **Bridal Customer:** `ananya@example.com` / `Bridal@2026`
- **Welcome Promo Coupon:** `BRIDALWELCOME` (10% off orders above ₹25,000, up to ₹15,000 off)

## 12. AWS EC2 Deployment Steps

1. Launch an **Amazon Linux 2023** EC2 instance (`t3.small` or `t2.micro` for testing).
2. Configure Security Group inbound rules: allow TCP `22` (SSH from your IP) and TCP `5000` (or `80`/`443` behind Nginx/ALB).
3. Attach the **`SvarnaHeritageEC2Role`** IAM Instance Profile.
4. Run `aws/create-dynamodb-tables.sh` once to provision the 8 DynamoDB tables and SNS topic.
5. Copy the project to `/opt/svarna-heritage` on the EC2 instance.
6. Set up `.env` from `.env.example` with `APP_MODE=aws`, `AWS_REGION`, `SNS_TOPIC_ARN`, and a strong random `SECRET_KEY`.
7. Install the virtualenv & dependencies, then enable the systemd service:
   ```bash
   sudo cp aws/svarna-heritage.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now svarna-heritage
   ```
8. Verify with `curl http://<EC2-PUBLIC-IP>:5000/api/health`.

## 13. Environment Variable Configuration

See [`.env.example`](.env.example). Only non-secret configuration belongs in environment variables:
- `APP_MODE` (`auto` | `local` | `aws`)
- `AWS_REGION` (default `ap-south-1`)
- `SNS_TOPIC_ARN`
- `DYNAMODB_USERS_TABLE`, `DYNAMODB_JEWELRY_TABLE`, `DYNAMODB_WISHLISTS_TABLE`, `DYNAMODB_CARTS_TABLE`, `DYNAMODB_COUPONS_TABLE`, `DYNAMODB_ORDERS_TABLE`, `DYNAMODB_QUIZ_TABLE`, `DYNAMODB_NOTIFICATIONS_TABLE`
- `FLASK_HOST`, `FLASK_PORT`, `FLASK_DEBUG`, `SECRET_KEY`

## 14. Testing Instructions

Check health endpoint:
```bash
curl http://127.0.0.1:5000/api/health
```
Verify key workflows:
1. Browse `/` and `/catalog`, filter by tradition (`Kerala`), search (`Lakshmi`).
2. Open a piece detail page, add to wishlist and shopping bag.
3. Visit `/quiz`, answer all 5 questions, verify a unique coupon is issued and logged in notifications.
4. Visit `/cart`, apply coupon, verify GST & shipping calculation.
5. Complete `/checkout`, confirm redirect to `/order/<id>` with SNS receipt.
6. Restart `app.py` and verify orders, coupons, wishlist, and catalog changes persist in `instance/demo_data.json`.
7. Sign in to `/admin` to test Inventory CRUD, order status update, coupon creation, and Test SNS alert.
