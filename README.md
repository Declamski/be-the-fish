# Be the Fish

A logbook web app for scuba divers, freedivers and spearfishers. Assignment 2 split the
Assignment 1 Flask monolith into two services with their own databases, a static UI,
CI/CD in GitHub Actions and a serverless deployment on Azure. Design decisions are in
[ADR.md](ADR.md), AI use is in [AI_USAGE.md](AI_USAGE.md), and the system description is
[system.yaml](system.yaml) plus one `openapi.yaml` per service.

**Live:** https://dvandamieu2024ui.z38.web.core.windows.net

The services scale to zero and the databases pause after an hour without use, so the first
request after a quiet period can take up to a minute. If the page says the service is
starting up, wait a moment and try again.

## What is where

| Part | Folder | Runs as |
|---|---|---|
| dives service: dives, feed, users and login | `services/dives/` | container, own SQL database `dives` |
| sites service: the dive site catalogue | `services/sites/` | container, own SQL database `sites` |
| UI: plain HTML/CSS/JavaScript | `ui/` | nginx locally, Azure Storage static website on Azure |
| Local database setup | `db/init.sql` | one-off compose service |
| CI and CD | `.github/workflows/` | GitHub Actions |

Dives calls sites over HTTP (`GET /api/sites/<id>`, found through `SITES_URL`, with a
2 second timeout). If sites is down, dive pages still work and show "site unavailable",
and saving a dive with a site gives a clear error.

## Run the whole system locally

Requires Docker (Docker Desktop on a Mac: turn on Rosetta for the SQL Server image).

```bash
git clone https://github.com/Declamski/be-the-fish.git
cd be-the-fish
cp .env.example .env        # then fill in the four values (letters and digits only)
docker compose up --build
```

| What | Address |
|---|---|
| UI | http://localhost:8080 |
| dives service | http://localhost:8000 |
| sites service | http://localhost:8001 |
| SQL Server | 127.0.0.1:1433 (user `sa`, password from `.env`) |

Each service applies its pending migrations on startup. `docker compose down` keeps the
data (named volume `sqlserver-data`); `docker compose down -v` deletes it.

To see the partial failure: `docker compose stop sites`, then open a dive in the UI.

## Run one service on its own

Needs Python 3.13, [uv](https://docs.astral.sh/uv/) and a SQL Server, for example the one
from compose (`docker compose up -d sqlserver db-init`). Every setting is an environment
variable; the full list with defaults is in [system.yaml](system.yaml).

```bash
cd services/sites
uv sync
PORT=8001 DATABASE_URL=mssql://sites_user:<password>@localhost:1433/sites uv run python app.py

cd services/dives
uv sync
DATABASE_URL=mssql://dives_user:<password>@localhost:1433/dives SECRET_KEY=<any long string> \
  SITES_URL=http://localhost:8001 uv run python app.py
```

`GET /health` on each service answers `{"status": "ok", "db": "ok", "version": "<sha>"}`
when it can read and write its own database, otherwise 503.

## Tests and coverage

The tests need a SQL Server; they create their own test database and never touch the
local or Azure data. Without `TEST_DATABASE_URL` the database tests are skipped.

```bash
cd services/dives
TEST_DATABASE_URL=mssql://sa:<password>@localhost:1433/dives_test \
  uv run pytest --cov=dives --cov=feed --cov=users --cov=migrate --cov=db --cov-report=term-missing

cd services/sites
TEST_DATABASE_URL=mssql://sa:<password>@localhost:1433/sites_test \
  uv run pytest --cov=sites --cov=migrate --cov=db --cov-report=term-missing
```

Result on 2026-11-28: **dives 135 passed, 87% coverage; sites 31 passed, 89%.** The
cross-seam test is `services/dives/tests/test_sites_seam.py` (a fake sites server that
answers, fails, is slow, or is not there; see ADR-9). Lint: `uvx ruff@0.17.5 check .`
in each service folder.

## How deployment works

Nothing is deployed by hand. Changes reach `main` only through pull requests.

- **CI** (`.github/workflows/ci.yml`, every push to a branch and every pull request):
  ruff, the tests of each service against a throwaway SQL Server with a 70% coverage
  minimum, `system.yaml` against `system.schema.json`, both `openapi.yaml` files, and a
  build of both images.
- **CD** (`.github/workflows/cd.yml`, every push to `main`): runs CI on the same commit
  first, then:
  1. pushes `ghcr.io/declamski/be-the-fish-dives:<sha>` and `-sites:<sha>` to GHCR,
  2. logs in to Azure as the managed identity `dvandam-ieu2024-github` through OIDC (no
     stored Azure password),
  3. updates both Container Apps with the new image; the database URLs and the token key
     are Container Apps secrets made from GitHub secrets,
  4. writes `ui/config.js` with both service URLs and uploads `ui/` to the storage
     account's `$web` container,
  5. fails unless both `/health` endpoints report the new commit's SHA within 5 minutes.

Azure resources (all in `rg-dvandam-ieu2024`): Container Apps `dvandam-ieu2024-dives` and
`dvandam-ieu2024-sites` (Consumption, 0 to 1 replicas) in environment `dvandam-ieu2024-env`,
SQL server `dvandam-ieu2024-sql` with the serverless databases `dvandam-ieu2024-dives-db`
and `dvandam-ieu2024-sites-db`, and storage account `dvandamieu2024ui` for the UI.

## Secrets

No password, key or connection string is in this repository or its history. Local
passwords live in `.env` (gitignored); on Azure they come from GitHub Actions secrets
(`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `DIVES_DB_PASSWORD`,
`SITES_DB_PASSWORD`, `SECRET_KEY`) and are passed to Container Apps as secrets.
Leaked-secret incidents: none so far.

## Initial Azure setup (one time, before the first deploy)

Done once by hand, following the course's A2 deployment guide. After this only the
pipeline changes anything in Azure. Run it in **bash** (type `bash` first on a Mac: zsh
breaks the `repo:...:ref:...` subject in step 6). No password is written in this file:
`read -s` asks for them without showing or saving them.

```bash
bash
PREFIX=dvandam-ieu2024
RG=rg-$PREFIX
LOCATION=italynorth                 # must be on the subscription's allowed-regions list
SQL_LOCATION=austriaeast            # see the note in step 4
APP_LOCATION=austriaeast            # Container Apps next to the database
UI_STORAGE=dvandamieu2024ui
SQL_SERVER=$PREFIX-sql
GH_REPO=Declamski/be-the-fish
```

**1. Subscription and region** (own Azure for Students subscription)
```bash
az login
az account set --subscription "Azure for Students"
az policy assignment list --query "[].parameters.listOfAllowedLocations.value" -o tsv
```

**2. Providers and resource group**
```bash
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.Sql Microsoft.Storage Microsoft.ManagedIdentity; do
  az provider register --namespace $p --wait
done
az group create --name $RG --location $LOCATION
```

**3. UI: Storage static website** (its web endpoint is the public URL)
```bash
az storage account create --name $UI_STORAGE --resource-group $RG --location $LOCATION \
  --kind StorageV2 --sku Standard_LRS
az storage blob service-properties update --account-name $UI_STORAGE \
  --static-website --index-document index.html --auth-mode login
UI_URL=$(az storage account show --name $UI_STORAGE --resource-group $RG \
  --query primaryEndpoints.web -o tsv)
echo $UI_URL
```

**4. SQL server and two serverless databases** (DB user passwords: letters and digits
only, 12+ characters with upper case, lower case and digits, because they go inside the
`mssql://` connection URL)

Region and free offer: on this subscription (checked 2026-11-26) `italynorth` and
`switzerlandnorth` refuse new SQL servers (`RegionDoesNotAllowProvisioning`), and
`belgiumcentral` and `austriaeast` answer "Provisioning of free limit database is not
supported" (the guide says the same for `spaincentral`). So the SQL server is in
`austriaeast` and the databases use the brief's settings (§7.3) instead of the free offer:
serverless, auto-pause at the shortest delay Azure allows for this size (60 minutes; 15 is
refused) and max 2 GB. Note: a failed `az sql server create` leaves the name tied to that
region inside the resource group, so check a region first with
`az rest --method get --url "https://management.azure.com/subscriptions/<id>/providers/Microsoft.Sql/locations/<region>/capabilities?api-version=2021-11-01" --query status`
(it must say `Available`).
```bash
read -s -p "SQL admin password: " SQL_ADMIN_PASSWORD; echo
az sql server create --name $SQL_SERVER --resource-group $RG --location $SQL_LOCATION \
  --admin-user sqladmin --admin-password "$SQL_ADMIN_PASSWORD"
az sql server firewall-rule create --resource-group $RG --server $SQL_SERVER \
  --name AllowAzureServices --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0
for svc in dives sites; do
  az sql db create --resource-group $RG --server $SQL_SERVER --name $PREFIX-$svc-db \
    --edition GeneralPurpose --compute-model Serverless --family Gen5 \
    --min-capacity 0.5 --capacity 1 --backup-storage-redundancy Local \
    --auto-pause-delay 60 --max-size 2GB
done
```
One contained user per database, which can only reach its own database. The firewall is
opened to this computer only while doing it. `sqlcmd` runs from the SQL Server Docker image.
```bash
read -s -p "dives DB password: " DIVES_DB_PASSWORD; echo
read -s -p "sites DB password: " SITES_DB_PASSWORD; echo
MY_IP=$(curl -s https://api.ipify.org)
az sql server firewall-rule create --resource-group $RG --server $SQL_SERVER \
  --name setup-my-ip --start-ip-address $MY_IP --end-ip-address $MY_IP
for svc in dives sites; do
  if [ $svc = dives ]; then PW=$DIVES_DB_PASSWORD; else PW=$SITES_DB_PASSWORD; fi
  docker run --rm --platform linux/amd64 -e SQLCMDPASSWORD="$SQL_ADMIN_PASSWORD" \
    --entrypoint /opt/mssql-tools18/bin/sqlcmd mcr.microsoft.com/mssql/server:2022-latest \
    -S $SQL_SERVER.database.windows.net -U sqladmin -d $PREFIX-$svc-db -b -Q "
      CREATE USER ${svc}_user WITH PASSWORD = '$PW';
      ALTER ROLE db_ddladmin ADD MEMBER ${svc}_user;
      ALTER ROLE db_datareader ADD MEMBER ${svc}_user;
      ALTER ROLE db_datawriter ADD MEMBER ${svc}_user;"
done
az sql server firewall-rule delete --resource-group $RG --server $SQL_SERVER --name setup-my-ip
```

**5. Container Apps** (placeholder image until the first deploy; min 0, max 1 replica)
```bash
az containerapp env create --name $PREFIX-env --resource-group $RG --location $APP_LOCATION
for svc in dives sites; do
  az containerapp create --name $PREFIX-$svc --resource-group $RG --environment $PREFIX-env \
    --image mcr.microsoft.com/k8se/quickstart:latest --target-port 8000 --ingress external \
    --min-replicas 0 --max-replicas 1 --cpu 0.25 --memory 0.5Gi
done
```
Environment variables and secrets (`DATABASE_URL`, `SECRET_KEY`, `SITES_URL`, `CORS_ORIGIN`)
are set by the CD workflow on every deploy, from GitHub secrets.

**6. The pipeline's identity** (managed identity + GitHub OIDC, no stored Azure password)
```bash
az identity create --name $PREFIX-github --resource-group $RG --location $APP_LOCATION
CLIENT_ID=$(az identity show --name $PREFIX-github --resource-group $RG --query clientId -o tsv)
PRINCIPAL_ID=$(az identity show --name $PREFIX-github --resource-group $RG --query principalId -o tsv)
RG_ID=$(az group show --name $RG --query id -o tsv)
az role assignment create --assignee-object-id $PRINCIPAL_ID \
  --assignee-principal-type ServicePrincipal --role Contributor --scope $RG_ID
# Contributor manages resources but cannot write the files inside storage. This role lets the
# pipeline upload ui/ to $web with its own login (no storage key), on the UI account only.
UI_STORAGE_ID=$(az storage account show --name $UI_STORAGE --resource-group $RG --query id -o tsv)
az role assignment create --assignee-object-id $PRINCIPAL_ID \
  --assignee-principal-type ServicePrincipal --role "Storage Blob Data Contributor" \
  --scope $UI_STORAGE_ID
# GitHub may send the subject with names or with numeric ids, so both are registered.
az identity federated-credential create --name github-main --identity-name $PREFIX-github \
  --resource-group $RG --issuer https://token.actions.githubusercontent.com \
  --subject "repo:${GH_REPO}:ref:refs/heads/main" --audiences api://AzureADTokenExchange
az identity federated-credential create --name github-main-ids --identity-name $PREFIX-github \
  --resource-group $RG --issuer https://token.actions.githubusercontent.com \
  --subject "repo:Declamski@189633300/be-the-fish@1387287070:ref:refs/heads/main" \
  --audiences api://AzureADTokenExchange
```

**7. GitHub secrets and variables** (needs `gh auth login`)
```bash
gh secret set AZURE_CLIENT_ID --repo $GH_REPO --body "$CLIENT_ID"
gh secret set AZURE_TENANT_ID --repo $GH_REPO --body "$(az account show --query tenantId -o tsv)"
gh secret set AZURE_SUBSCRIPTION_ID --repo $GH_REPO --body "$(az account show --query id -o tsv)"
gh secret set DIVES_DB_PASSWORD --repo $GH_REPO --body "$DIVES_DB_PASSWORD"
gh secret set SITES_DB_PASSWORD --repo $GH_REPO --body "$SITES_DB_PASSWORD"
gh secret set SECRET_KEY --repo $GH_REPO --body "$(openssl rand -hex 32)"
gh variable set PREFIX --repo $GH_REPO --body $PREFIX
gh variable set RESOURCE_GROUP --repo $GH_REPO --body $RG
gh variable set UI_STORAGE --repo $GH_REPO --body $UI_STORAGE
```

**8. Read access for the professors**
```bash
for p in amartini@faculty.ie.edu bserra@faculty.ie.edu; do
  az role assignment create --assignee $p --role Reader --scope $RG_ID
done
```
