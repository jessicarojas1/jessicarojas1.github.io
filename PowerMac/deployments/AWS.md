# AWS (Commercial + GovCloud) — PowerMac

> **Applicability:** the app runs on users' Macs. AWS hosts the **release artifacts and download portal** (S3 + CloudFront, or the Docker portal on ECS/EKS) and can provide the **macOS build host** (EC2 Mac instances) for signing/notarization. Managed fleets install via MDM (Jamf, Kandji, Intune) pointing at the S3 object.

Cross-links: [DEPLOYMENT](../docs/DEPLOYMENT.md) · [KUBERNETES](KUBERNETES.md) · [SECURITY](../docs/SECURITY.md)

## 1. Deployment architecture
- **Build:** EC2 Mac (`mac2.metal`, Apple Silicon) runs `scripts/build-app.sh` with a Developer ID identity and `notarytool`.
- **Publish:** zip + `.sha256` uploaded to a private S3 bucket; CloudFront (OAC) serves them with the portal page. (Alternative: the Docker portal on ECS Fargate/EKS.)
- **Install:** users download from CloudFront, or MDM deploys the package.

## 2. Topology
```
 EC2 Mac (build/sign/notarize) ──PutObject──► S3 (private, versioned, SSE-KMS)
                                                   ▲ OAC
 users / MDM ──HTTPS──► CloudFront ────────────────┘
```

## 3. Prerequisites
AWS account (or GovCloud account), S3 bucket, CloudFront distribution (Commercial; in GovCloud use an ALB + ECS portal or a Commercial CloudFront fronting is **not** allowed for GovCloud data — see §5), Apple Developer ID certificate, EC2 Mac dedicated host (optional).

## 4. Identity & credentials
- Build host uses an **instance profile** (no static keys) with least privilege:
```json
{ "Version": "2012-10-17", "Statement": [
  { "Effect": "Allow", "Action": ["s3:PutObject"], "Resource": "arn:aws:s3:::powermac-releases/releases/*" },
  { "Effect": "Allow", "Action": ["kms:GenerateDataKey"], "Resource": "arn:aws:kms:us-east-1:123456789012:key/<key-id>" } ] }
```
  In GovCloud the ARNs use partition `arn:aws-us-gov:`.
- Apple notary credentials: AWS Secrets Manager secret read by the build host role (`secretsmanager:GetSecretValue` on that one ARN), loaded into a temporary keychain profile.
- CloudFront reads S3 via **Origin Access Control**; the bucket blocks all public access.

## 5. Environment variables
| Variable | Example | Purpose |
|---|---|---|
| `AWS_REGION` (Commercial) | `us-east-1` | Partition `aws` |
| `AWS_REGION` (GovCloud) | `us-gov-west-1` | Partition `aws-us-gov` |
| `AWS_USE_FIPS_ENDPOINT` (GovCloud) | `true` | Use `s3-fips.us-gov-west-1.amazonaws.com` etc. |
| `RELEASE_BUCKET` | `powermac-releases` | Artifact bucket |
| `NOTARY_SECRET_ID` | `powermac/notary` | Secrets Manager secret name |
| `SIGN_IDENTITY` | `Developer ID Application: Acme (TEAMID)` | Code-signing identity on the build host |

GovCloud note: CloudFront is a Commercial-partition service; for GovCloud-only delivery serve the portal from ECS/EKS + ALB in GovCloud with ACM certificates.

## 6. Configuration references
| Item | Example | Purpose |
|---|---|---|
| S3 versioning | Enabled | Rollback to previous zip |
| SSE | `aws:kms` | Encryption at rest |
| CloudFront response headers policy | `Content-Disposition: attachment` for `*.zip` | Force download |
| Object key | `releases/1.0.0/PowerMac-macOS.zip` | Immutable per version |

## 7. Verification
```bash
aws s3 cp dist/PowerMac-macOS.zip s3://$RELEASE_BUCKET/releases/1.0.0/ --sse aws:kms
aws s3 cp dist/PowerMac-macOS.zip.sha256 s3://$RELEASE_BUCKET/releases/1.0.0/
curl -fsSL https://<distribution>/releases/1.0.0/PowerMac-macOS.zip -o /tmp/pm.zip
shasum -a 256 /tmp/pm.zip     # equals the published hash
spctl -a -vv /Applications/PowerMac.app   # "Notarized Developer ID" for signed builds
```

## 8. Day-2 operations
Each release: new immutable prefix; update the portal link; keep the last N versions; CloudFront invalidation only for the “latest” alias.

## 9. Troubleshooting
| Symptom | Fix |
|---|---|
| 403 from CloudFront | OAC not attached / bucket policy missing the distribution ARN. |
| “cannot be opened because the developer cannot be verified” | Build not notarized — notarize + staple, or follow the Open Anyway steps. |
| GovCloud FIPS errors | Set `AWS_USE_FIPS_ENDPOINT=true` and use `aws-us-gov` ARNs. |
