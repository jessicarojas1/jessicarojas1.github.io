# AWS (Commercial and GovCloud)

Not deployed to AWS yet. Storage uses `boto3` and has been tested against the local backend only.

## 1. Architecture

ECS Fargate or EKS runs the image as separate web and worker services. RDS for PostgreSQL 16 holds
the data, S3 the encrypted documents, Secrets Manager the keys.

## 2. Topology

    Route 53 ──> ALB (ACM certificate, WAF) ──> web tasks ──┬──> RDS PostgreSQL, Multi-AZ
                          private subnets       worker ─────┼──> S3 through a gateway endpoint
                                                            └──> Secrets Manager, SMTP, identity provider

## 3. Prerequisites

A VPC with private subnets, an ALB with an ACM certificate, RDS PostgreSQL 16 (encrypted, with an
application account that is not the master user), an S3 bucket used by **one** deployment only
(Signet deletes objects it does not know), an ECR repository.

S3 bucket: block public access, versioning, default encryption, a lifecycle rule that removes old
versions after your recovery window. Until that rule applies, disposed documents still exist as old
versions, but their keys are destroyed.

## 4. Identity and credentials

Use the ECS task role, IRSA or EKS Pod Identity. No access keys. `boto3` finds the role by itself.
Replace `aws` with `aws-us-gov` in GovCloud.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], "Resource": "arn:aws:s3:::example-signet/*" },
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::example-signet" },
    { "Effect": "Allow", "Action": ["kms:GenerateDataKey", "kms:Decrypt"], "Resource": "arn:aws:kms:us-east-1:111122223333:key/KEY-ID" }
  ]
}
```

The KMS statement is needed only with a customer-managed key. The ECS *execution* role needs
`secretsmanager:GetSecretValue` for the Signet secrets, and nothing else needs it.

## 5. Environment variables

| Variable | Commercial | GovCloud | Purpose |
|---|---|---|---|
| `SIGNET_STORAGE_BACKEND` | `s3` | `s3` | Object storage |
| `SIGNET_S3_BUCKET` | `example-signet` | `example-signet-gov` | Bucket |
| `SIGNET_S3_REGION` | `us-east-1` | `us-gov-west-1` | Region |
| `SIGNET_S3_ENDPOINT` | empty | `https://s3-fips.us-gov-west-1.amazonaws.com` | FIPS endpoint |
| `SIGNET_S3_KMS_KEY` | `arn:aws:kms:…` | `arn:aws-us-gov:kms:…` | Optional customer-managed key |

From Secrets Manager, as `secrets` of the task definition: `SIGNET_MASTER_KEY`, `SIGNET_AUDIT_KEY`,
`SIGNET_JWT_SECRET`, `SIGNET_DATABASE_URL` (add `?sslmode=verify-full&sslrootcert=system`, or the
path of the RDS bundle), `SIGNET_SMTP_PASSWORD`.

## 6. Configuration references

| Variable | Example | Purpose |
|---|---|---|
| `SIGNET_BASE_URL` | `https://sign.example.com` | Address in links |
| `SIGNET_TRUSTED_PROXIES` | `1` | The ALB. `2` with CloudFront in front of it |
| `SIGNET_SMTP_HOST` | `email-smtp.us-east-1.amazonaws.com` | SES. In GovCloud `email-smtp.us-gov-west-1.amazonaws.com` |
| `SIGNET_OUTBOUND_ALLOWLIST` | `login.microsoftonline.us` | Hosts Signet may call. S3 is not affected |

Run `migrate` as a one-off task before each update. ALB health check path: `/health/ready`.

## 7. Verification

- The target group is healthy and sign-in works.
- Upload a PDF and open it again: write and read work. `aws s3 ls s3://example-signet --recursive`
  shows objects without readable content.
- Complete a document, then run `python -m app.cli verify-audit` with ECS Exec.
- The task starts only if all secrets were resolved. The log names a missing one.

## 8. Day-2 operations

- RDS automated backups with point-in-time recovery, S3 versioning. Keep the master and audit key in
  a second account or region. See [docs/DISASTER_RECOVERY.md](../docs/DISASTER_RECOVERY.md).
- Logs are JSON lines on standard output; send them to CloudWatch.
- Alarms: unhealthy targets, RDS storage and connections, worker task count, `"level": "ERROR"`.

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| `AccessDenied` on upload | Task role (not execution role), bucket policy, KMS key policy |
| Timeouts to S3 | Gateway endpoint in the route table of the private subnets |
| Every visitor has the same address in the audit log | `SIGNET_TRUSTED_PROXIES` |
| `must be owner` during migration | The application account has to own the database |
