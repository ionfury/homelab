resource "aws_iam_user" "billing_reader" {
  name = "grafana-billing-reader"

  tags = {
    managed-by = "opentofu"
    purpose    = "billing-dashboard"
  }
}

resource "aws_iam_access_key" "billing_reader" {
  user = aws_iam_user.billing_reader.name
}

resource "aws_iam_user_policy" "billing_reader" {
  name = "grafana-billing-reader"
  user = aws_iam_user.billing_reader.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadCloudWatchMetrics"
        Effect = "Allow"
        Action = [
          "cloudwatch:GetMetricData",
          "cloudwatch:ListMetrics"
        ]
        Resource = "*"
      }
    ]
  })
}

resource "aws_ssm_parameter" "access_key_id" {
  for_each = var.clusters

  name        = "/homelab/kubernetes/${each.key}/grafana-billing/access-key-id"
  description = "AWS access key ID for the Grafana billing datasource in cluster '${each.key}'."
  type        = "SecureString"
  value       = aws_iam_access_key.billing_reader.id
}

resource "aws_ssm_parameter" "secret_access_key" {
  for_each = var.clusters

  name        = "/homelab/kubernetes/${each.key}/grafana-billing/secret-access-key"
  description = "AWS secret access key for the Grafana billing datasource in cluster '${each.key}'."
  type        = "SecureString"
  value       = aws_iam_access_key.billing_reader.secret
}

resource "aws_budgets_budget" "monthly" {
  name         = "homelab-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = toset(["ACTUAL", "FORECASTED"])

    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = 100
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value
      subscriber_email_addresses = [var.alert_email]
    }
  }
}
