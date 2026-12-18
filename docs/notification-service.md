# Notification service

| | |
|---|---|
| Role | `notification_service` |
| Image | `ghcr.io/dearlavion/dearlavion-spring-notification-service` |
| In k3s | Service `notification:8083`, cluster only |
| Docker (`normal`) | port 8083 |
| Deploy | **homelab-deploy-apps → `service` = `notification-service`**, or `package` = `travelbesty` (deployed first in that package) |

Needs the auth service running first (it verifies tokens). The service has no health endpoint, so
readiness is a TCP check on port 8083.

## One-time setup (homelab repo, Settings → Secrets and variables → Actions)

| Type | Name | Value |
|---|---|---|
| Secret | `NOTIFICATION_MONGODB_URI` | Atlas connection string including the database name |
| Secret | `NOTIFICATION_SMTP_PASSWORD` | Gmail app password of the sender account |
| Secret | `NOTIFICATION_SMTP_USERNAME` | optional, default is the sender (`dearlavion@gmail.com`) |
| Secret | `STORE_INTERNAL_API_KEY` | **required here**, and must be the same value the store engine uses (it sends it as `X-Internal-Api-Key`) |

`GHCR_TOKEN`, `GHCR_USER`, `NET_PREFIX` are already used. The token must be able to read the new image.
Also give `SOURCE_REPO_TOKEN` access to the notification repo, and add `HOMELAB_DISPATCH_TOKEN` and
`DEARLAVION_BUILD_KEY` to that repo for its **Homelab DEV** workflow.

## Settings

All in `ansible/roles/notification_service/defaults/main.yml`: sender, SMTP host, frontend URL used in
email links, Kafka address, memory. The image's own `application-dev.yml` still contains the
defaults for local use; the deploy overrides them with environment variables.

## Who calls it

- The **store engine** calls it inside the cluster (`NOTIFICATION_SERVICE_URL`, set by the `store_service` role) for newsletter and popular-kit emails, with `X-Internal-Api-Key`.
- The **storefront** calls `/api/notification/notification/email/kit` (nginx in `travel_besty_ui` forwards only that path; the UI image's `homelab` environment sets `notificationUrl: '/api/notification'`). The UI needs the `notification` Service to exist, so it is deployed before the UI.

## Kafka

Disabled: there is no Kafka in this homelab, so `notification_service_kafka_enabled` is `false` and the listeners
do not start. Email and in-app endpoints work; nothing driven by Kafka events (new user, booking, wish events) arrives.
To enable it, set `notification_service_kafka_bootstrap` to a resolvable broker address and
`notification_service_kafka_enabled: true`.
