# Optional module: remote probes on AWS

- 1 Lambda (container image from `services/probe-lambda`), EventBridge schedule every minute
- S3 bucket for reports (versioning + Object Lock)
- CloudWatch log retention: 7 days
- AWS Budgets alert
Not needed for self-hosting.
