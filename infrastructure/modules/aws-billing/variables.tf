variable "clusters" {
  description = "Set of cluster names that read the billing credentials"
  type        = set(string)
}

variable "alert_email" {
  description = "Address notified when the monthly budget is exceeded"
  type        = string
}

variable "monthly_budget_usd" {
  description = "Monthly AWS spend limit that triggers a notification"
  type        = number
  default     = 10
}
