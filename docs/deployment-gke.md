# Deploying to Google Kubernetes Engine

This sets up everything the [Release workflow](../.github/workflows/release.yml) needs. You do it
**once**; after that, pushing a tag like `v0.1.0` builds, pushes and deploys automatically.

No Terraform and no service-account keys: everything is `gcloud`, and GitHub Actions authenticates
with **Workload Identity Federation** (short-lived tokens through OIDC).

```
GitHub Actions ──OIDC──▶ Workload Identity Pool ──▶ github-deployer SA ──▶ Artifact Registry (push image)
                                                                      └──▶ GKE Autopilot (helm upgrade)
```

## Prerequisites

- A Google Cloud project with billing enabled, and `gcloud` installed and logged in (`gcloud auth login`)
- `gh` (GitHub CLI) logged in, to set repository variables. Alternatively, use the GitHub web UI.
- `kubectl` for checking on the cluster: `gcloud components install kubectl gke-gcloud-auth-plugin`

The commands below are for **bash** (Git Bash on Windows works). Set these first:

```sh
export PROJECT_ID="your-project-id"
export REGION="us-central1"
export CLUSTER="api-ingest"
export AR_REPO="api-ingest"
export GITHUB_REPO="helloanuruddha/api-ingest"
export DEPLOYER="github-deployer"

gcloud config set project "$PROJECT_ID"
export PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
```

## 1. Enable the APIs

```sh
gcloud services enable \
  container.googleapis.com \
  artifactregistry.googleapis.com \
  iamcredentials.googleapis.com \
  sts.googleapis.com
```

## 2. Artifact Registry repository for the images

```sh
gcloud artifacts repositories create "$AR_REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="api-ingest container images"
```

## 3. GKE Autopilot cluster

Autopilot manages the nodes: you pay for the pods' requested CPU and memory, and node security,
upgrades and scaling are handled for you.

```sh
gcloud container clusters create-auto "$CLUSTER" --region="$REGION"
```

This takes a few minutes. The cluster's nodes pull images from Artifact Registry as the Compute Engine
default service account, so make sure it can read the repository:

```sh
gcloud artifacts repositories add-iam-policy-binding "$AR_REPO" \
  --location="$REGION" \
  --member="serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role="roles/artifactregistry.reader"
```

## 4. Deployer service account (least privilege)

```sh
gcloud iam service-accounts create "$DEPLOYER" --display-name="GitHub Actions deployer for api-ingest"
export DEPLOYER_EMAIL="${DEPLOYER}@${PROJECT_ID}.iam.gserviceaccount.com"

# Push images to this one repository only.
gcloud artifacts repositories add-iam-policy-binding "$AR_REPO" \
  --location="$REGION" \
  --member="serviceAccount:${DEPLOYER_EMAIL}" \
  --role="roles/artifactregistry.writer"

# Deploy workloads into GKE clusters in this project.
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${DEPLOYER_EMAIL}" \
  --role="roles/container.developer"
```

## 5. Workload Identity Federation for GitHub Actions

```sh
gcloud iam workload-identity-pools create github \
  --location=global \
  --display-name="GitHub Actions"

# Only tokens from this repository are accepted.
gcloud iam workload-identity-pools providers create-oidc github \
  --location=global \
  --workload-identity-pool=github \
  --issuer-uri="https://token.actions.githubusercontent.com" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition="assertion.repository == '${GITHUB_REPO}'"

# Allow workflows from this repository to act as the deployer service account.
gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER_EMAIL" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/attribute.repository/${GITHUB_REPO}"
```

## 6. Tell GitHub where to deploy

These are **variables**, not secrets: none of them is sensitive, because access is granted by the
trust relationship above, not by knowing these values.

```sh
gh variable set GCP_PROJECT_ID      --repo "$GITHUB_REPO" --body "$PROJECT_ID"
gh variable set GCP_REGION          --repo "$GITHUB_REPO" --body "$REGION"
gh variable set GKE_CLUSTER         --repo "$GITHUB_REPO" --body "$CLUSTER"
gh variable set ARTIFACT_REPO       --repo "$GITHUB_REPO" --body "$AR_REPO"
gh variable set WIF_SERVICE_ACCOUNT --repo "$GITHUB_REPO" --body "$DEPLOYER_EMAIL"
gh variable set WIF_PROVIDER        --repo "$GITHUB_REPO" \
  --body "projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github/providers/github"
```

Optional, but recommended: in **GitHub → Settings → Environments → production**, add yourself as a
required reviewer, so every deployment waits for your approval.

## 7. Release

```sh
git tag v0.1.0
git push origin v0.1.0
```

Or run **Actions → Release → Run workflow** to deploy the current `main`. The workflow:

1. builds the image and pushes `…/api-ingest:sha-<commit>` (plus `:v0.1.0` for tags)
2. runs `helm upgrade --install` with `deploy/values-gke.yaml`, and rolls back automatically if the new
   pods don't become ready
3. runs `helm test`, which calls `/readyz` and `/v1/plugins` from inside the cluster

## 8. Check it

```sh
gcloud container clusters get-credentials "$CLUSTER" --region="$REGION"
kubectl -n api-ingest get pods,svc,ingress,hpa

# The public load balancer takes about 5-10 minutes to get an IP and pass its health checks.
export IP="$(kubectl -n api-ingest get ingress api-ingest -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
curl "http://$IP/v1/plugins"
curl "http://$IP/v1/plugins/open_meteo/modules/current?city=Colombo"
# API docs: http://$IP/docs
```

Logs are in **Cloud Logging** (structured JSON, filterable by `jsonPayload.request_id`), and metrics are
in **Cloud Monitoring → Metrics explorer**, under `prometheus/api_ingest_*`.

## Optional: require an API key

```sh
kubectl -n api-ingest create secret generic api-ingest-secrets \
  --from-literal=APP_API_KEYS="$(openssl rand -hex 24)"
```

Then uncomment `envFromSecrets` in `deploy/values-gke.yaml` and release again. Callers send the key in
the `X-API-Key` header. To rotate it, put both keys (comma-separated) in the secret, move callers over,
then remove the old key.

## Optional: static IP and HTTPS

```sh
gcloud compute addresses create api-ingest-ip --global
```

Then set `kubernetes.io/ingress.global-static-ip-name: api-ingest-ip` in `deploy/values-gke.yaml`. For
HTTPS with a domain name, add a Google-managed certificate (`networking.gke.io/managed-certificates`).

## Cost and clean-up

You pay for what's running: the pods' CPU and memory requests (about 0.6 vCPU in total with Redis),
the Autopilot cluster fee (GKE's free tier credit covers one Autopilot or zonal cluster per billing
account), and the load balancer. Check the current prices on the GKE and Cloud Load Balancing pricing
pages. **Delete everything when you're not demoing:**

```sh
gcloud container clusters delete "$CLUSTER" --region="$REGION" --quiet
gcloud artifacts repositories delete "$AR_REPO" --location="$REGION" --quiet
gcloud compute addresses delete api-ingest-ip --global --quiet   # only if you created it
```

The Workload Identity pool and the service account cost nothing and can stay.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Release jobs are **skipped** | The repository variables from step 6 aren't set |
| `auth` step: `Permission 'iam.serviceAccounts.getAccessToken' denied` | The `workloadIdentityUser` binding (step 5) doesn't match the repository name |
| Pods stuck in `ImagePullBackOff` | The node service account lacks `artifactregistry.reader` (step 3) |
| Ingress has no IP, or returns 502 for a while | Normal for the first 5-10 minutes while Google's health checks converge |
| `helm upgrade` times out | Inspect with `kubectl -n api-ingest describe pod` and `kubectl -n api-ingest logs deploy/api-ingest` |
