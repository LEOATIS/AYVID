###############################################################################
# Compute Engine VM hosting the IBKR Gateway, paper runner, and the C++
# kill-switch watchdog. Has to be a long-lived VM (NOT Cloud Run) because:
#
#   - IB TWS / Gateway holds a stateful TCP socket
#   - C++ watchdog needs O_DIRECT mmap access to /tmp/ayvid_risk.mmap
#   - Cron-style jobs (graph propose, graph refine) run on a fixed schedule
#
# Boot script installs Docker, pulls the execution image, and starts:
#   1. ibgateway         (head-less IBC + IB Gateway)
#   2. ayvid-runner      (Python paper runner)
#   3. ayvid-watchdog    (compiled C++ kill switch with libcurl IB flatten)
###############################################################################

resource "google_service_account_iam_member" "vm_uses_sa" {
  service_account_id = "projects/${var.project_id}/serviceAccounts/${var.service_account_email}"
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${var.service_account_email}"
}

# ─── Deployer-SA bindings (GitHub Actions → IAP SSH) ───────────────────────
# These previously lived out-of-band, drifted, and produced the May-12
# `runner@compute.<id>: Permission denied (publickey)` outage in
# .github/workflows/deploy-gcp.yml's `Roll execution VM container` job.
# Pinning them here keeps the deploy path reproducible after any IAM audit
# or accidental policy revert. The set is minimum-viable for the workflow:
#
#   compute.osLogin              ── SSH in via OS Login instead of the
#                                   propagation-racy project-metadata key
#                                   path that broke on May 12
#   iap.tunnelResourceAccessor   ── the `--tunnel-through-iap` flag
#   iam.serviceAccountUser on    ── required when the deployer SA differs
#       the *runtime* SA            from the runtime SA (so SSH can "act as"
#                                   the instance's identity). Today they're
#                                   the same (GH Actions impersonates
#                                   ayvid-runtime directly via WIF) and this
#                                   binding self-applies via `vm_uses_sa`
#                                   above — the conditional resource below
#                                   no-ops in that case and only fires if
#                                   a future split introduces a dedicated
#                                   deployer SA.

resource "google_project_iam_member" "deployer_os_login" {
  project = var.project_id
  role    = "roles/compute.osLogin"
  member  = "serviceAccount:${var.deployer_service_account_email}"
}

resource "google_project_iam_member" "deployer_iap_tunnel" {
  project = var.project_id
  role    = "roles/iap.tunnelResourceAccessor"
  member  = "serviceAccount:${var.deployer_service_account_email}"
}

resource "google_service_account_iam_member" "deployer_acts_as_runtime_sa" {
  # Skip when deployer == runtime: the existing `vm_uses_sa` resource above
  # already grants `serviceAccountUser` on the runtime SA to itself. Two
  # `_iam_member` resources owning the same (role, member) tuple is brittle
  # — if either is destroyed terraform may revoke the live binding even
  # though the other still claims it. The conditional keeps this resource
  # forward-compatible for a future split (dedicated deployer SA) without
  # creating a redundant binding today.
  count              = var.deployer_service_account_email == var.service_account_email ? 0 : 1
  service_account_id = "projects/${var.project_id}/serviceAccounts/${var.service_account_email}"
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${var.deployer_service_account_email}"
}

resource "google_compute_instance" "execution" {
  name = "ayvid-execution"
  # P1-deploy: switched from n2-standard-4 to e2-standard-4 because
  # n2 inventory in us-central1 was depleted at apply time. e2 is the
  # same vCPU/memory class (4/16) on a different hardware pool, costs
  # ~30% less, and is fine for IBC + paper-runner — n2's only
  # advantage was AVX-512 which neither IBC nor the runner uses.
  machine_type = "e2-standard-4"
  zone         = var.zone

  tags = ["ayvid", "execution", "ibkr"]

  boot_disk {
    initialize_params {
      image = "projects/cos-cloud/global/images/family/cos-stable"
      size  = 50
      type  = "pd-balanced"
    }
  }

  network_interface {
    network = "default"
    access_config {
      // Ephemeral public IP — IBC needs outbound to gdc.ibllc.com:4001.
      // Inbound is firewalled to 22 + 8000 only.
    }
  }

  service_account {
    email  = var.service_account_email
    scopes = ["cloud-platform"]
  }

  metadata = {
    "google-logging-enabled" = "true"
    # Force OS Login on THIS instance only (project metadata untouched so
    # other VMs keep their existing SSH posture). OS Login routes
    # `gcloud compute ssh` through the IAM-checked OS-Login API instead of
    # the project-level SSH-key metadata path, which raced propagation on
    # May 12 and produced 4 consecutive `Permission denied (publickey)`
    # failures in the `Roll execution VM container` job. With this flag
    # plus the `roles/compute.osLogin` binding granted to the deployer SA
    # in this file, gcloud authenticates as `sa_<numericId>` deterministically.
    "enable-oslogin" = "TRUE"
  }

  metadata_startup_script = <<-EOT
    #!/bin/bash
    set -euo pipefail
    # No `set -x`: this script reads secrets, and xtrace would copy them to
    # the serial console and Cloud Logging.

    REGION="${var.region}"
    PROJECT="${var.project_id}"
    IMAGE="${"$REGION"}-docker.pkg.dev/${"$PROJECT"}/ayvid/ayvid-execution:${var.image_tag}"

    # Container-Optimized OS has Docker pre-installed but does NOT
    # ship gcloud. Authenticate Docker against Artifact Registry by
    # asking the metadata server for an OAuth2 access token (the VM's
    # service account has roles/artifactregistry.reader from main.tf).
    docker --version
    METADATA_HEADER="Metadata-Flavor: Google"
    METADATA_BASE="http://metadata.google.internal/computeMetadata/v1"
    ACCESS_TOKEN=$(curl -sf -H "$METADATA_HEADER" \
        "$METADATA_BASE/instance/service-accounts/default/token" \
        | tr -d '\n' \
        | sed -n 's/.*"access_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
    if [ -z "$ACCESS_TOKEN" ]; then
        echo "FATAL: could not obtain access token from metadata server" >&2
        exit 1
    fi
    # Container-Optimized OS has a read-only root filesystem, so the
    # default docker config dir (/root/.docker) cannot be written.
    # Pin DOCKER_CONFIG to /var/lib (writable on COS) and use it
    # consistently for login + pull + run below.
    export DOCKER_CONFIG=/var/lib/docker-config
    mkdir -p "$DOCKER_CONFIG"
    chmod 700 "$DOCKER_CONFIG"
    echo "$ACCESS_TOKEN" | docker --config "$DOCKER_CONFIG" login \
        -u oauth2accesstoken --password-stdin "$REGION-docker.pkg.dev"

    # Pull every secret into env-file form for the container. We hit
    # the Secret Manager REST API directly with the same access token
    # because gcloud is unavailable on COS.
    #
    # JSON parsing uses python3 (already present on COS) instead of a
    # sed regex. The previous regex assumed compact `"data":"..."`
    # JSON, but the API returns pretty-printed `"data": "..."` with a
    # space after the colon — so the sed never matched and EVERY
    # secret silently fell through to "empty payload", leaving the
    # runner with zero API keys. Same fix applied in
    # scripts/vm_redeploy.sh — see the comment block there for the
    # incident history.
    SECRETS_FILE=/var/run/ayvid.env
    : > $SECRETS_FILE
    for secret_id in ${join(" ", [for s in google_secret_manager_secret.ayvid : s.secret_id])}; do
        env_name=$(echo "$secret_id" | sed 's/^ayvid-//' | tr '[:lower:]-' '[:upper:]_')
        encoded=$(curl -sf -H "Authorization: Bearer $ACCESS_TOKEN" \
            "https://secretmanager.googleapis.com/v1/projects/$PROJECT/secrets/$secret_id/versions/latest:access" \
            | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("payload",{}).get("data",""))')
        if [ -z "$encoded" ]; then
            echo "WARN: secret $secret_id returned empty payload" >&2
            continue
        fi
        value=$(echo "$encoded" | base64 -d)
        printf '%s=%s\n' "$env_name" "$value" >> $SECRETS_FILE
    done
    # Shared live-artifact location so VM writer + Cloud Run reader
    # look at the same source of truth.
    printf 'AYVID_LIVE_GCS_BUCKET=%s\n' "${var.project_id}-tfstate" >> $SECRETS_FILE
    printf 'AYVID_LIVE_GCS_PREFIX=%s\n' "live_state" >> $SECRETS_FILE

    # Execution + orchestration knobs. These were previously implicit
    # defaults (AUTO_EXECUTE=False, no LLM swarm); pin them here so the
    # paper VM continuously generates LLM signals AND fills them on a
    # paper IB account. IB_LIVE requires flipping EXECUTION_MODE +
    # LIVE_TRADING_CONFIRMED both, deliberately.
    #
    # AUTO_EXECUTE intentionally omitted — it's defined in
    # `infra/main.tf:secret_ids` as `ayvid-auto-execute` and the secret-
    # discovery loop above already wrote it to $SECRETS_FILE. A hardcoded
    # duplicate here produced a second `AUTO_EXECUTE=` line; docker's
    # `--env-file` last-wins semantics meant the literal `true` overrode
    # the secret silently, so an emergency `gcloud secrets versions add
    # ayvid-auto-execute --data-file=<(echo false)` would have NO effect.
    # Same reasoning for PAPER_TRADING (also in secret_ids).
    printf 'EXECUTION_MODE=%s\n'             "ib_paper"  >> $SECRETS_FILE
    printf 'LIVE_TRADING_CONFIRMED=%s\n'     "false"     >> $SECRETS_FILE
    printf 'CONTINUOUS_PIPELINE_ENABLED=%s\n' "true"     >> $SECRETS_FILE
    printf 'LLM_ORCHESTRATION_ENABLED=%s\n'  "true"      >> $SECRETS_FILE
    printf 'LLM_SIGNAL_TIMEOUT_SECONDS=%s\n' "45"        >> $SECRETS_FILE
    printf 'LLM_MAX_CONCURRENT_SIGNALS=%s\n' "5"         >> $SECRETS_FILE

    chmod 600 $SECRETS_FILE

    # --- IB Gateway container ----------------------------------------------
    # Uses gnzsnz/ib-gateway image:
    #   https://github.com/gnzsnz/ib-gateway-docker/pkgs/container/ib-gateway
    #
    # We map host 127.0.0.1:7497 -> container 4002 (paper API port).
    # AYVID runner then connects to IB_HOST/IB_PORT from secrets.
    IBGW_IMAGE="ghcr.io/gnzsnz/ib-gateway:latest"
    IBGW_USER=$(grep -E '^IB_GATEWAY_USERNAME=' "$SECRETS_FILE" | cut -d= -f2- || true)
    IBGW_PASS=$(grep -E '^IB_GATEWAY_PASSWORD=' "$SECRETS_FILE" | cut -d= -f2- || true)
    IBGW_MODE=$(grep -E '^IB_GATEWAY_TRADING_MODE=' "$SECRETS_FILE" | cut -d= -f2- || true)
    [ -z "$IBGW_MODE" ] && IBGW_MODE="paper"

    docker --config "$DOCKER_CONFIG" pull "$IBGW_IMAGE"
    docker rm -f ib-gateway 2>/dev/null || true
    if [ -n "$IBGW_USER" ] && [ -n "$IBGW_PASS" ] && [ "$IBGW_USER" != "placeholder" ] && [ "$IBGW_PASS" != "placeholder" ]; then
        # Credentials go in through a 0600 env file, never on the command
        # line, where `ps` and logs can see them.
        IBGW_ENV_FILE=$(mktemp)
        chmod 600 "$IBGW_ENV_FILE"
        printf 'TWS_USERID=%s\nTWS_PASSWORD=%s\n' "$IBGW_USER" "$IBGW_PASS" > "$IBGW_ENV_FILE"
        docker run -d --restart=always --name ib-gateway \
            --env-file "$IBGW_ENV_FILE" \
            -e TRADING_MODE="$IBGW_MODE" \
            -e READ_ONLY_API=no \
            -e AUTO_RESTART_TIME="23:45" \
            -p 127.0.0.1:7497:4002 \
            "$IBGW_IMAGE"
        rm -f "$IBGW_ENV_FILE"
    else
        echo "WARN: IB_GATEWAY_USERNAME/PASSWORD missing; IB gateway container not started."
    fi

    # Wait up to ~5 minutes for IB port readiness if gateway was started.
    ib_ready=false
    for _ in $(seq 1 60); do
        if timeout 1 bash -c "echo > /dev/tcp/127.0.0.1/7497" >/dev/null 2>&1; then
            ib_ready=true
            break
        fi
        sleep 5
    done

    # --- Persisted volumes --------------------------------------------------
    # Bind-mounting these into the container makes live/* and
    # data_store/* survive every restart. The runner already mirrors
    # them to gs://${var.project_id}-tfstate/live_state/ via
    # _sync_path_to_gcs, so a fresh VM (or a `terraform taint
    # google_compute_instance.execution`) hydrates from the cloud copy
    # below instead of starting at 0 snapshots.
    HOST_LIVE_DIR=/var/lib/ayvid/live
    HOST_DATA_DIR=/var/lib/ayvid/data_store
    mkdir -p "$HOST_LIVE_DIR" "$HOST_DATA_DIR"
    # uid/gid 1001 = `ayvid` user inside the container (Dockerfile.execution).
    # Without this chown the runner crashes EACCES on every write into
    # /app/live and Docker restart-loops on boot.
    chown -R 1001:1001 "$HOST_LIVE_DIR" "$HOST_DATA_DIR"

    GCS_BUCKET="${var.project_id}-tfstate"
    GCS_PREFIX="live_state"

    # Hydrate from GCS using the metadata server's access token + the
    # GCS JSON API. We avoid gsutil because COS doesn't ship it.
    hydrate_from_gcs() {
        local rel_prefix="$1"
        local dest_dir="$2"
        local list_url="https://storage.googleapis.com/storage/v1/b/$GCS_BUCKET/o?prefix=$GCS_PREFIX/$rel_prefix/"
        local objects
        objects=$(curl -sf -H "Authorization: Bearer $ACCESS_TOKEN" "$list_url" 2>/dev/null \
            | sed -n 's/.*"name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' || true)
        [ -z "$objects" ] && { echo "hydrate: no objects under $GCS_PREFIX/$rel_prefix/"; return 0; }
        while IFS= read -r obj; do
            [ -z "$obj" ] && continue
            case "$obj" in */) continue ;; esac
            local rel="$${obj#$GCS_PREFIX/$rel_prefix/}"
            local out="$dest_dir/$rel"
            mkdir -p "$(dirname "$out")"
            local encoded
            encoded=$(python3 -c 'import urllib.parse,sys; print(urllib.parse.quote(sys.argv[1], safe=""))' "$obj")
            curl -sf -H "Authorization: Bearer $ACCESS_TOKEN" \
                "https://storage.googleapis.com/storage/v1/b/$GCS_BUCKET/o/$encoded?alt=media" \
                > "$out" && echo "hydrated $rel"
        done <<< "$objects"
    }
    hydrate_from_gcs "live"       "$HOST_LIVE_DIR"       || true
    hydrate_from_gcs "data_store" "$HOST_DATA_DIR"       || true
    # Re-chown after hydrate: the GCS read above writes as root.
    chown -R 1001:1001 "$HOST_LIVE_DIR" "$HOST_DATA_DIR"

    # --- AYVID runner container --------------------------------------------
    docker --config "$DOCKER_CONFIG" pull "$IMAGE"

    # Seed reference data baked into the image. The runner reads bars
    # from data_store/{ohlcv,intraday} but never writes them — they're
    # static reference data shipped via COPY . . in Dockerfile.execution.
    # The data_store bind-mount below shadows them, and the runner falls
    # into the cold-start "no_local_data" branch on every cycle
    # (paper_runner.py:919-947). Skip subdirs already populated by GCS
    # hydrate so signal_book.json etc. survive.
    TMP_CID=$(docker --config "$DOCKER_CONFIG" create "$IMAGE")
    for sub in ohlcv intraday indices; do
        if [ -d "$HOST_DATA_DIR/$sub" ] && [ "$(ls -A "$HOST_DATA_DIR/$sub" 2>/dev/null | head -1)" ]; then
            echo "data_store/$sub already populated — skipping image seed"
            continue
        fi
        if docker --config "$DOCKER_CONFIG" cp "$TMP_CID:/app/data_store/$sub" "$HOST_DATA_DIR/" 2>/dev/null; then
            echo "seeded data_store/$sub from image"
        fi
    done
    docker --config "$DOCKER_CONFIG" rm "$TMP_CID" >/dev/null 2>&1 || true
    chown -R 1001:1001 "$HOST_DATA_DIR"

    docker rm -f ayvid-execution 2>/dev/null || true

    RUNNER_ARGS=(python -m cli.app trade paper-start --with-pipeline --equity 1000000 --interval 60)
    if [ "$ib_ready" != "true" ]; then
        echo "WARN: IB gateway not ready on 127.0.0.1:7497; starting AYVID runner in --shadow mode."
        RUNNER_ARGS=(python -m cli.app trade paper-start --shadow --with-pipeline --equity 1000000 --interval 60)
    fi

    docker run -d --restart=always --name ayvid-execution \
        --env-file $SECRETS_FILE \
        --cap-add=SYS_PTRACE \
        --tmpfs /tmp:exec,size=128m \
        -v "$HOST_LIVE_DIR":/app/live \
        -v "$HOST_DATA_DIR":/app/data_store \
        -p 8001:8001 \
        "$IMAGE" \
        "$${RUNNER_ARGS[@]}"
  EOT

  scheduling {
    preemptible         = false
    automatic_restart   = true
    on_host_maintenance = "MIGRATE"
  }

  depends_on = [
    google_artifact_registry_repository.ayvid_docker,
    google_secret_manager_secret_iam_member.backend_can_read_secrets,
  ]
}

resource "google_compute_firewall" "execution_ssh" {
  # P1-16: the previous default was source_ranges = ["0.0.0.0/0"],
  # which exposed the IBKR-connected host to the internet on port 22
  # — worst-possible posture for a box that holds live broker creds
  # and an mmap'd kill-switch. The rule is now driven by the
  # `ssh_source_ranges` variable (default: empty), so operators MUST
  # either pass explicit CIDRs or tunnel through IAP (recommended).
  count   = length(var.ssh_source_ranges) == 0 ? 0 : 1
  name    = "ayvid-execution-ssh"
  network = "default"

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  source_ranges = var.ssh_source_ranges
  target_tags   = ["execution"]
}

output "execution_vm_name" {
  description = "Compute Engine VM name running the IB Gateway + paper runner + C++ kill switch."
  value       = google_compute_instance.execution.name
}

output "execution_vm_external_ip" {
  description = "External IP address of the execution VM."
  value       = google_compute_instance.execution.network_interface[0].access_config[0].nat_ip
}
