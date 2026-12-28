# AWS billing dashboard setup

One-time steps for the Grafana `costs` dashboard. The `global` stack creates the `grafana-billing-reader` IAM user, its SSM parameters and the `homelab-monthly` budget.

## 1. Allow the terragrunt user to manage budgets

Run with an AWS administrator profile. The `terragrunt` user cannot grant this to itself.

```bash
aws iam put-user-policy --profile <admin-profile> \
  --user-name terragrunt \
  --policy-name homelab-budgets \
  --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["budgets:ViewBudget","budgets:ModifyBudget","budgets:ListTagsForResource"],"Resource":"*"}]}'
```

## 2. Turn on billing metrics

Sign in as the root user or a billing administrator. Open Billing and Cost Management, then Billing preferences, then Alert preferences, and enable **CloudWatch billing alerts**. This cannot be turned off again. The first data point can take several hours.

## 3. Create the IAM user and budget

```bash
task tg:plan-global
task tg:apply-global
```

Expect 10 additions in `aws-billing`. The `pki`, `ingress-pki`, `lldap-secrets` and `authelia-secrets` units also replace their local backup file on every plan, because its content holds a timestamp. Stop if the plan changes anything else.

## 4. Verify after the PR merges

```bash
kubectl --context live -n monitoring get externalsecret grafana-cloudwatch-credentials
kubectl --context live -n monitoring rollout status deployment/grafana
```

Open `https://grafana.internal.tomnowak.work/d/costs`.
