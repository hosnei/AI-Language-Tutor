# Deployment and CI/CD

Sprechstunde runs for free on one Oracle Cloud "Always Free" virtual machine, behind HTTPS,
with two copies of the app: **staging** (password-protected, updated on every merge) and
**production** (updated when you push a version tag). GitHub Actions tests every change,
builds one Docker image per commit, and promotes that same image from staging to
production.

```
your laptop ── pull request ──► GitHub Actions CI
                                  lint · lock check · 93 tests (incl. migrations) · JS check
                                  · shellcheck · Docker build + smoke test
           ── merge to main ───► image ghcr.io/<you>/sprechstunde:sha-abc1234 (arm64 + amd64)
                                  └─► deploy to STAGING  https://<name>-staging.duckdns.org
           ── git tag v0.3.0 ──► same image retagged v0.3.0
                                  └─► backup ─► deploy to PRODUCTION  https://<name>.duckdns.org
                                      (automatic rollback if /readyz does not report v0.3.0)

Oracle VM (Ubuntu 24.04, ARM)   /opt/sprechstunde
  caddy    :80 :443   Let's Encrypt certificates, gzip, security headers, staging password
  app      production   volume prod-data    (SQLite, backups, TTS cache)   prod.env
  staging  staging      volume staging-data                                staging.env
  cron     03:15 backup of production (14 kept) · weekly Docker image clean-up
```

## What it costs

| Piece | Service | Free allowance (October 2026) |
| --- | --- | --- |
| Server | Oracle Cloud Always Free, `VM.Standard.A1.Flex` | 2 ARM cores, 12 GB RAM, 200 GB disk, 10 TB traffic/month, a reserved public IP |
| Address and HTTPS | DuckDNS subdomain + Caddy (Let's Encrypt) | free |
| Code, CI/CD | GitHub private repo + Actions | 2,000 minutes/month; one merge ≈ 8 minutes, so ≈ 250 merges |
| Docker images | GitHub Container Registry (private) | 500 MB storage (one image ≈ 70 MB compressed; old `sha-` tags can be deleted) |
| AI | Groq free tier | see "Free tier limits" in ARCHITECTURE.md (quota per Groq account) |
| Monitoring (optional) | UptimeRobot | 50 checks every 5 minutes |

Oracle asks for a bank card to verify your identity but does not charge Always Free
resources. Two caveats:
- **Idle reclamation.** Oracle may reclaim Always Free VMs it considers idle, and this
  app uses little CPU. Upgrading the account to **Pay-As-You-Go** avoids this and still
  costs nothing within the free limits. Add a budget alert of $1 so any accidental
  charge is visible at once.
- **Capacity.** Creating the VM can fail with "Out of capacity". Retry later, or pick
  another availability domain.

## One-time setup

You do these steps once. Allow about an hour.

### 1. Put the code on GitHub (private)

On github.com: **New repository**, name `sprechstunde`, **Private**, with no README.
Then, in the project folder:

```bash
git remote add origin https://github.com/<you>/sprechstunde.git
git push -u origin main
```

The CI workflow runs at once: it tests, builds the image and publishes it to GHCR as
`ghcr.io/<you>/sprechstunde:main`. The staging deploy is skipped until step 7.

`.env` (your Groq key) and `data/` (your local database) are in `.gitignore` and never
leave your laptop.

### 2. Create the Oracle account and the VM

1. Sign up at https://signup.cloud.oracle.com.
   - **Home region:** pick one close to your learners, for example Spain Central (Madrid)
     or France South (Marseille) for Morocco. Always Free VMs exist only in the home
     region, and it cannot be changed later.
   - **Billing:** then upgrade to Pay-As-You-Go (Billing → Upgrade), and create a budget
     with an alert at $1 (Billing → Budgets).
2. Go to **Compute → Instances → Create instance**:
   - **Image:** Canonical Ubuntu 24.04.
   - **Shape:** Ampere `VM.Standard.A1.Flex`, 2 OCPUs, 12 GB memory.
   - **Networking:** create a VCN with a public subnet, and assign a public IPv4 address.
   - **SSH keys:** upload *your own* public key (for example `~/.ssh/id_ed25519.pub`;
     create one with `ssh-keygen -t ed25519` if needed).
   - **Boot volume:** the default 50 GB is enough.
3. Make the IP permanent. On the instance page, open **Attached VNICs**, then the VNIC,
   then **IPv4 addresses**. Edit the address and choose **Reserved public IP**.
4. Open the web ports. Under **Networking**, open the VCN, then the subnet, then its
   **Security list**. Add ingress rules from `0.0.0.0/0`:
   - TCP port 80;
   - TCP port 443;
   - UDP port 443 (optional; it enables HTTP/3).

### 3. Two DuckDNS addresses

1. Sign in at https://www.duckdns.org.
2. Create two subdomains, for example `sprechstunde` and `sprechstunde-staging`. If a
   name is taken, choose another and use it everywhere below.
3. Set both to the VM's public IP.

### 4. A key for GitHub Actions

GitHub Actions uses this key to reach the VM. Create it on your laptop, with no passphrase:

```bash
ssh-keygen -t ed25519 -f sprechstunde-deploy -C github-deploy -N ""
```

This creates two files:
- `sprechstunde-deploy.pub` is the public key, which goes on the VM (next step).
- `sprechstunde-deploy` is the private key, which goes into GitHub (step 7).

Do not commit either file.

### 5. Prepare the VM

```bash
scp -r deploy ubuntu@<VM_IP>:~
ssh ubuntu@<VM_IP> "sudo bash ~/deploy/bootstrap.sh '$(cat sprechstunde-deploy.pub)'"
```

`bootstrap.sh` sets up the VM:
- installs Docker and turns on automatic security updates;
- opens ports 80 and 443 in the VM's own firewall (Oracle's Ubuntu image blocks them);
- adds 2 GB of swap;
- creates the `deploy` user, which can only log in with that key;
- creates `/opt/sprechstunde` and installs the cron jobs.

It is safe to run again.

### 6. Fill in the settings on the VM

```bash
ssh ubuntu@<VM_IP>
cd /opt/sprechstunde
sudo docker run --rm caddy:2.10 caddy hash-password --plaintext 'a-long-staging-password'
sudo -u deploy nano .env           # IMAGE, the two domains, your email, staging user + hash
sudo -u deploy nano prod.env       # GROQ_API_KEY for production
sudo -u deploy nano staging.env    # GROQ_API_KEY for staging (or empty = demo mode)
```

- **IMAGE:** `ghcr.io/<your-github-user-in-lowercase>/sprechstunde`.
- **Staging password hash:** keep the single quotes around it in `.env`. The hash
  contains `$` signs.
- **Groq quotas:** a quota belongs to the Groq account (organization), not to the key.
  For staging, use a key from a second free Groq account, or leave it empty, so testing
  never eats into production's daily requests.

### 7. Connect GitHub to the VM

In the repo, open **Settings → Secrets and variables → Actions**.

**Secrets:**

| Name | Value |
| --- | --- |
| `DEPLOY_HOST` | the VM's public IP |
| `DEPLOY_USER` | `deploy` |
| `DEPLOY_SSH_KEY` | the whole content of the private key file `sprechstunde-deploy` |
| `DEPLOY_KNOWN_HOSTS` | the output of `ssh-keyscan -t ed25519 <VM_IP>` |

**Variables:** `DEPLOY_ENABLED` = `true`.

The VM never stores a GitHub token. Each deploy logs the VM in to GHCR with the
workflow's short-lived token, and logs it out at the end.

### 8. First deploys

1. **Staging.** Go to **Actions → CI → Run workflow** on `main`. When it finishes, open
   `https://<name>-staging.duckdns.org/readyz` (with the staging password). It reports
   `"version": "sha-…"`.
2. **Production.**

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

   Then open `https://<name>.duckdns.org/readyz`. It reports `"version": "v0.1.0"`.
   Open the site on your phone and try the microphone: it needs HTTPS, which is now in
   place.
3. **Monitoring (optional).** In UptimeRobot, add an HTTP monitor on
   `https://<name>.duckdns.org/readyz` every 5 minutes, with email alerts.

## Day-to-day workflow

```bash
git switch -c feature/better-dictionary     # 1. work on a branch
make test && make lint                      #    (same checks as CI)
git push -u origin feature/better-dictionary
# 2. open a pull request: CI runs; merge when it is green
# 3. the merge deploys staging automatically: try it on https://<name>-staging.duckdns.org
git switch main && git pull
git tag v0.2.0 && git push origin v0.2.0    # 4. release: production gets the same image
```

**What happens on a release:**
1. The workflow checks that the tag is on `main`.
2. It waits for that commit's image, retags it, and connects to the VM over SSH.
3. `deploy.sh` backs up production and pulls the image.
4. It restarts the app. The app migrates the database on startup.
5. It waits until `/readyz` reports the new version.
6. If the app does not come up within 90 seconds, `deploy.sh` restarts the previous
   version and the workflow fails.

Each deploy means a few seconds of restart. Release when few learners are practising.

**Rules that keep this safe:**
- **Changing a table** (`app/db/tables.py`): run `make migration m="add exam_city to
  profiles"`, read the generated file in `app/db/migrations/versions/`, and commit it.
  `tests/test_migrations.py` fails if you forget.
- **Keep migrations additive.** Add a column (nullable or with a default), deploy, and
  only remove the old one in a later release. That way the previous version still runs
  on the new schema, so a rollback never breaks.
- **Changing dependencies** in `pyproject.toml`: run `make lock` and commit
  `requirements*.lock`. CI fails if the lock is stale.
- **Never put secrets in the repo.** Keys live in `.env` on your laptop and in
  `prod.env` / `staging.env` on the VM.

**Dependabot** opens a weekly pull request for each of: Python packages, GitHub Actions,
and Docker images. CI tests it; merge it like any other pull request.

## Operations

All commands run on the VM, in `/opt/sprechstunde`, as the `deploy` user. Get a shell
with `ssh ubuntu@<VM_IP>`, then `sudo -iu deploy` and `cd /opt/sprechstunde`.

| Task | Command |
| --- | --- |
| What runs where | `bash deploy.sh status` |
| Live logs (JSON) | `docker compose logs -f app` (or `staging`, `caddy`) |
| Backup now | `bash deploy.sh backup` |
| List backups | `docker compose exec app ls -lh /data/backups /data/backups/before-deploy` |
| Roll back production | GitHub: **Actions → Release → Run workflow**, tag `v0.1.0` (any earlier release) |
| Deploy by hand | `bash deploy.sh app v0.1.0` (after `docker login ghcr.io`) |
| Restart | `docker compose restart app` |

### Restore a backup

Backups are consistent copies of the SQLite database:
- one every night, at 03:15 UTC, with the last 14 kept;
- one before each production deploy, with the last 10 kept in `before-deploy/`.

```bash
docker compose stop app
docker compose run --rm --no-deps app python -m app.tools.backup restore \
  /data/backups/sprechstunde-20261020-031500.db.gz
docker compose up -d app
```

The replaced database is kept next to it as `sprechstunde.db.before-restore`.

**Off-site copies.** The backups live on the VM's own disk. For a copy elsewhere, now and
then download the latest one to your laptop:

```bash
ssh ubuntu@<VM_IP> "cd /opt/sprechstunde && sudo docker compose exec -T app \
  sh -c 'cat \$(ls -1 /data/backups/*.db.gz | tail -n 1)'" > latest-backup.db.gz
```

You can also sync the backups to Oracle Object Storage, which includes 20 GB in Always
Free, with `rclone`.

### Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| No certificate; `caddy` logs show ACME errors | The DuckDNS name does not point to the VM, or port 80/443 is closed in the Oracle security list. |
| `502` on the site | The app container is down: `docker compose logs app`. |
| Deploy fails with `cannot pull` | The tag does not exist, or the CI for that commit failed. |
| Deploy fails with `denied` from ghcr.io | The package is not linked to the repo. Check the repo's **Packages** page. |
| `401` on staging | That is the staging password (basic auth). |
| `503 provider_busy` | Groq's per-minute limit. The browser retries by itself; see ARCHITECTURE.md. |
| The VM was stopped by Oracle | Idle reclamation: upgrade the account to Pay-As-You-Go (see above). |

## Limits of this setup, and what comes next

- **One VM, one worker per environment.** That is fine for dozens of learners at once.
  The app keeps rate limits and locks in memory, so more workers would need Redis first
  (see "Scaling path" in ARCHITECTURE.md).
- **Downtime on deploy.** Each deploy restarts the app for a few seconds. Blue-green
  deploys behind Caddy would remove that.
- **Shared machine.** Staging and production share the VM's CPU, memory and disk. Both
  are light, but a runaway staging build could slow production.
- **Production gate.** On a private repo, GitHub's required reviewers and branch
  protection need a paid plan, so the gate is the deliberate act of pushing a tag. On a
  public repo, or with GitHub Pro, add an `environment: production` with required
  reviewers to `release.yml`.
