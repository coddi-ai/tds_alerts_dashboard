# Production verification — mailing Spec 1, change 1

- Date: 2026-12-21
- Written from a development machine, with **no production access**: no shell on the ECS task, no production logs, no AWS console.
- Every item that needs production is therefore marked **NOT VERIFIED**. The "What the code says" column gives what the repository shows, so the person with access knows what to check and what answer to expect.
- Nothing in production was read or changed. No S3 object was written.

| # | Item | Status | What the code says | What to run in production to close it |
|---|------|--------|--------------------|----------------------------------------|
| 1 | Deployed commit, branch, `DEPLOY_STATUS`, image | **NOT VERIFIED**: no access to the ECS task definition or the running container. | There are two app images:<br>• `Dockerfile.app` runs `python dashboard/app.py`. The schedulers start at import, as a single process.<br>• The root `Dockerfile` runs `gunicorn --workers 1 --threads 8 dashboard.app:server`, also one process.<br>`docker-compose.yml` builds `Dockerfile.app`. Production treats `DEPLOY_STATUS=poc` as production (`config.is_production`). Local HEAD is `6731fc1` on `reviewByPancho`, with a large uncommitted working copy. | Task definition: image tag, Dockerfile, `DEPLOY_STATUS`. In the container: `git rev-parse HEAD` or the image label. |
| 2 | High-severity per-alert mail live? What it sent (F-37) | **NOT VERIFIED** | `high_severity_alert.py` exists in commit `6731fc1`, but `config.high_severity_enabled("emin")` decides whether it runs. The record is `logs/mailing/high_severity/emin.json`, with one `handled` entry per FusionID: `baseline` / `sending` / `sent`. The slot markers are `logs/mailing/emin_<date>_high_severity_HHMM.json`. | `cat logs/mailing/high_severity/emin.json`; `ls -lt logs/mailing/ \| grep high_severity \| head`; grep the app log for `high-severity alerts check`. |
| 3 | Fleet mails and Monday probe | **NOT VERIFIED** | Records are in `logs/mailing/fleet_history/{fleet_critical,fleet_evolution,fleet_probe}_emin_<date>.json`, with statuses `running` / `ok` / `failed` / `gated` (and, after this change, `unknown`). | `ls -lt logs/mailing/fleet_history/ \| head -20` and read the newest of each kind. |
| 4 | `logs/` and `data/` persistent? Shared by main and dev? | **NOT VERIFIED** | `docker-compose.yml` bind-mounts `./logs:/app/logs` read-write and `./data` read-only. `Dockerfile.app` says data "is excluded by .dockerignore: mount it at runtime (EFS/S3 sync)". Whether ECS mounts EFS for `/app/logs`, and whether the main and dev services share the same file system, is not in the repository. **If `logs/` is not persistent, every exactly-once marker is lost on each deploy.** | Task definition volumes and mount points for both services. Compare EFS access points or ids. |
| 5 | Alerts V2 switch in production | **NOT VERIFIED** | The committed `config/alerts_v2.yaml` has `enabled: false`; this working copy has `true` (uncommitted). `ALERTS_V2_ENABLED` overrides the file. After Spec 1 change 4 the alert mails read V1 whatever the value; with the switch on they log `alert mails read V1 while V2 is enabled`. | `grep enabled config/alerts_v2.yaml` in the container; `echo $ALERTS_V2_ENABLED`. |
| 6 | S3 prefixes the mirror downloads **and deletes locally** | Partly answered from code; production env **NOT VERIFIED** | `src/data/s3_downloader.py` mirrors `MultiTechnique Alerts/` into the data root. It **deletes every local file under that root that is not in S3**; only `telemetry/*/silver/signals_minute/` is excluded. Other stores already write under that prefix (`alerts/golden`, `alert_followup`, `ai_evaluations`). **The Spec 2 stores must not sit under `MultiTechnique Alerts/`** (or any prefix mirrored into `data/`). A sibling prefix such as `mailing-state/` is outside the mirror. `logs/` is never touched by the mirror. | Confirm the env vars of the mirror (bucket, prefix) in the task definition. |
| 7 | S3 conditional writes (`If-None-Match: *`, `If-Match`) | **NOT VERIFIED**: needs a real S3 write; held for the owner's approval. | `requirements.txt` pins `boto3==1.42.30`. `put_object` accepts `IfNoneMatch` and `IfMatch` in that version. S3 supports both on general-purpose buckets since 2024. | On a scratch prefix (e.g. `mailing-state-scratch/`):<br>1. `put_object(IfNoneMatch="*")` twice: the second call must return 412.<br>2. `put_object(IfMatch=<etag>)` with a stale etag must return 412.<br>3. Delete the objects. |
| 8 | IAM of the app role and of the dev machines | **NOT VERIFIED** | The repository has no IAM policy. Memory notes a 2026-11 incident in which dev machines with write credentials ran `--sync-s3` (Rule 4 of the master spec). | `aws iam get-role-policy` / `list-attached-role-policies` for the task role and for the dev users. Check `s3:PutObject` / `s3:DeleteObject` on the production prefixes. |

## Backup of `logs/mailing` and `logs/partitions`

**Not done.** It is a write to the production S3 bucket, and it must run on the production machine, because only that machine holds the real markers. The machine this note was written on has development copies only.

Proposed command, run in the production container before the first deploy of Spec 1:

```
aws s3 cp logs/mailing    s3://<bucket>/mailing-backup/2026-12-21/logs/mailing/    --recursive
aws s3 cp logs/partitions s3://<bucket>/mailing-backup/2026-12-21/logs/partitions/ --recursive
```

The `mailing-backup/` prefix is outside `MultiTechnique Alerts/`, so the mirror never deletes it locally.
