#!/usr/bin/env bash
# Creates all Amazon DynamoDB tables and SNS topic for Svarna Heritage.
# Prerequisites: AWS CLI v2 configured via IAM identity (no hardcoded keys).
set -euo pipefail

REGION="${AWS_REGION:-ap-south-1}"

echo "Creating DynamoDB tables in region: ${REGION}"

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_USERS_TABLE:-SvarnaUsers}" \
  --attribute-definitions \
    AttributeName=user_id,AttributeType=S \
    AttributeName=email,AttributeType=S \
  --key-schema AttributeName=user_id,KeyType=HASH \
  --global-secondary-indexes '[
    {
      "IndexName": "email-index",
      "KeySchema": [{"AttributeName": "email", "KeyType": "HASH"}],
      "Projection": {"ProjectionType": "ALL"}
    }
  ]' \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_JEWELRY_TABLE:-SvarnaJewelry}" \
  --attribute-definitions AttributeName=item_id,AttributeType=S \
  --key-schema AttributeName=item_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_WISHLISTS_TABLE:-SvarnaWishlists}" \
  --attribute-definitions \
    AttributeName=owner_id,AttributeType=S \
    AttributeName=item_id,AttributeType=S \
  --key-schema \
    AttributeName=owner_id,KeyType=HASH \
    AttributeName=item_id,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_CARTS_TABLE:-SvarnaCarts}" \
  --attribute-definitions \
    AttributeName=owner_id,AttributeType=S \
    AttributeName=item_id,AttributeType=S \
  --key-schema \
    AttributeName=owner_id,KeyType=HASH \
    AttributeName=item_id,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_COUPONS_TABLE:-SvarnaCoupons}" \
  --attribute-definitions AttributeName=coupon_code,AttributeType=S \
  --key-schema AttributeName=coupon_code,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_ORDERS_TABLE:-SvarnaOrders}" \
  --attribute-definitions \
    AttributeName=owner_id,AttributeType=S \
    AttributeName=order_id,AttributeType=S \
  --key-schema \
    AttributeName=owner_id,KeyType=HASH \
    AttributeName=order_id,KeyType=RANGE \
  --global-secondary-indexes '[
    {
      "IndexName": "order_id-index",
      "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
      "Projection": {"ProjectionType": "ALL"}
    }
  ]' \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_QUIZ_TABLE:-SvarnaQuizAttempts}" \
  --attribute-definitions \
    AttributeName=owner_id,AttributeType=S \
    AttributeName=attempt_id,AttributeType=S \
  --key-schema \
    AttributeName=owner_id,KeyType=HASH \
    AttributeName=attempt_id,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table \
  --region "${REGION}" \
  --table-name "${DYNAMODB_NOTIFICATIONS_TABLE:-SvarnaNotifications}" \
  --attribute-definitions AttributeName=notification_id,AttributeType=S \
  --key-schema AttributeName=notification_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

echo "Creating Amazon SNS topic..."
SNS_ARN=$(aws sns create-topic \
  --region "${REGION}" \
  --name svarna-heritage-notifications \
  --query 'TopicArn' \
  --output text)

echo "Done! Export SNS_TOPIC_ARN=${SNS_ARN} in your EC2 environment."
echo "Subscribe your store owner email with:"
echo "  aws sns subscribe --region ${REGION} --topic-arn ${SNS_ARN} --protocol email --notification-endpoint owner@example.com"
