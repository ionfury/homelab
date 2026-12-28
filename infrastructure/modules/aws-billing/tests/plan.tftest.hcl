mock_provider "aws" {
  alias = "mock"
}

variables {
  clusters    = ["dev", "live"]
  alert_email = "owner@example.com"
}

run "writes_credentials_per_cluster" {
  command = plan
  providers = {
    aws = aws.mock
  }

  assert {
    condition     = aws_ssm_parameter.access_key_id["live"].name == "/homelab/kubernetes/live/grafana-billing/access-key-id"
    error_message = "Access key path should match the ExternalSecret"
  }

  assert {
    condition     = aws_ssm_parameter.secret_access_key["dev"].name == "/homelab/kubernetes/dev/grafana-billing/secret-access-key"
    error_message = "Secret key path should match the ExternalSecret"
  }
}

run "notifies_on_actual_and_forecast" {
  command = plan
  providers = {
    aws = aws.mock
  }

  assert {
    condition     = aws_budgets_budget.monthly.limit_amount == "10"
    error_message = "Default monthly budget should be 10 USD"
  }

  assert {
    condition     = length(aws_budgets_budget.monthly.notification) == 2
    error_message = "Budget should notify on actual and forecasted spend"
  }
}
