# LabelmeUp

<p align="center">
  <a href="https://github.com/Sidtyagi001/LabelmeUp">
    <img src="docs/assets/hero-banner.png" alt="LabelmeUp — offline-first centralized image and video annotation platform with labelme desktop, FastAPI dashboards, human review, versioned revisions and QA handoff" width="100%">
  </a>
</p>

<p align="center">
  <strong>Offline-first centralized image &amp; video annotation platform with <code>labelme-batch</code></strong><br>
  <sub>labelme 5.4.1 desktop · FastAPI dashboards · SQLite · S3-compatible storage · human review, revision &amp; QA</sub>
</p>

<p align="center">
  <a href="#quickstart-tldr"><strong>Quickstart</strong></a> ·
  <a href="#screenshots"><strong>Screenshots</strong></a> ·
  <a href="#what-is-labelmeup"><strong>What is LabelmeUp?</strong></a> ·
  <a href="#architecture"><strong>Architecture</strong></a> ·
  <a href="#api-reference-summary"><strong>API</strong></a> ·
  <a href="#quick-answers-faq"><strong>Quick Answers</strong></a> ·
  <a href="#troubleshooting--faq"><strong>Troubleshooting</strong></a>
</p>

<p align="center">
  <a href="https://github.com/Sidtyagi001/LabelmeUp"><img src="https://img.shields.io/badge/GitHub-Sidtyagi001%2FLabelmeUp-181717?logo=github" alt="LabelmeUp on GitHub"></a>
  <a href="https://github.com/Sidtyagi001/LabelmeUp/releases/tag/v0.2-proto"><img src="https://img.shields.io/badge/Status-v0.2--proto-orange" alt="LabelmeUp status: v0.2-proto"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-GPL--3.0-blue" alt="License: GPL-3.0"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11"></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&amp;logoColor=white" alt="Backend: FastAPI"></a>
  <a href="https://github.com/wkentaro/labelme"><img src="https://img.shields.io/badge/Desktop-labelme%205.4.1%20%2B%20PyQt5-41CD52" alt="Desktop: labelme 5.4.1 + PyQt5"></a>
  <a href="https://aws.amazon.com/s3/"><img src="https://img.shields.io/badge/Storage-local%20S3%20%7C%20MinIO%20%7C%20S3%20%7C%20Wasabi-FF9900" alt="Storage: local S3, MinIO, S3, Wasabi"></a>
  <a href="#how-local-mode-works"><img src="https://img.shields.io/badge/Mode-local--first%20%2F%20offline--capable-4B5563" alt="Mode: local-first / offline-capable"></a>
</p>

> **Project status:** `v0.2-proto` is a demo/acceptance prototype, not a production-hardened service. All core workflows are implemented and automated tests pass; browser-click, real registry-write, real-display labelme and real cloud-storage checks that remain manual are listed in [What remains unverified](#what-remains-unverified).

---

## What is LabelmeUp?

**LabelmeUp** is an offline-first, human-in-the-loop data annotation platform that combines two sibling projects in one monorepo:

1. **`platform-proto`** — a FastAPI + SQLite + S3-compatible backend and browser dashboards for admins, leads and annotators; and
2. **`labelme-batch`** — a desktop annotation client built on **labelme 5.4.1** with a built-in **Batch** menu, a **Platform** menu, canonical dataset packaging, split uploads, offline queues, one-time launch tokens and Windows URL-protocol support.

It is designed for computer-vision teams that want a complete **annotation → review → revision → QA** workflow that runs fully offline on one machine, while keeping a clean configuration path to real S3, Wasabi, MinIO, PostgreSQL, HTTPS and production deployment.

**In one sentence:** LabelmeUp adds a centralized, reviewable, versioned annotation workflow around the familiar offline **labelme** desktop editor — without requiring the cloud.

### LabelmeUp vs. plain labelme

| Capability | Plain labelme desktop | LabelmeUp |
|---|---|---|
| Image annotation (polygons, rectangles, labels, flags) | Yes | Yes — via `labelme-batch` |
| Multi-user roles & scoped assignments | — | Admin / Lead / Annotator, enforced server-side |
| Video assignment & frame extraction workflow | Not built in | Platform menu: download, extract, annotate, submit |
| Human review & versioned rework | — | Reject with reason → version + 1 resubmission |
| Canonical dataset packages & split uploads | — | `labelme-dataset-v1` deterministic zip, resume, versioning |
| Offline queue & retry | — | Legacy submissions and dataset packages queue and retry |
| Tracked QA handoff | Manual copies | QA jobs copy approved items to downstream buckets with per-item retry |
| Storage flexibility | Local disk | Local S3 stand-in, MinIO, S3 or Wasabi; global and per-project configs |

### At a Glance (Key Facts)

| Fact | Detail |
|---|---|
| **What is it?** | Offline-first image & video annotation platform with human review, versioned rework and tracked QA handoff |
| **Monorepo layout** | [`platform-proto/`](platform-proto/) (server + dashboards) and [`labelme-batch/`](labelme-batch/) (desktop client) as siblings |
| **Desktop client** | labelme 5.4.1 + PyQt5 with **Batch** menu (15 actions) and **Platform** menu (11 actions) |
| **Backend** | FastAPI + SQLAlchemy + static HTML/CSS/JS dashboards (no frontend build); Python 3.11 |
| **Database** | SQLite by default (`platform-proto/data/platform.db`); SQLAlchemy URL allows PostgreSQL in production |
| **Object storage** | Bundled local S3 stand-in (offline default), MinIO via Docker Compose, or S3 / Wasabi / MinIO through storage configs |
| **Project types** | `annotation` projects with ordered labels; `classification` projects with ordered flags |
| **Review model** | Immutable versions `1..N` per assignment/batch; rejection requires a reason; rejected work is re-uploaded as version + 1 |
| **Offline queue** | `%USERPROFILE%\.labelme_platform\queue\` for legacy zips and canonical dataset packages |
| **Auth & roles** | JWT HS256 + bcrypt; server-side role, ownership and lead-scope checks (`401` / `403` / `404`) |
| **Security** | Fernet-encrypted S3 secrets, one-time SHA-256 launch tokens, presigned single-object URLs, path/zip-slip validation |
| **License** | GPL-3.0 (inherits labelme's license) |
| **Status** | `v0.2-proto` — working demo/acceptance prototype; see [What remains unverified](#what-remains-unverified) |
| **Tested on** | Windows 10/11, Python 3.11.16, uvicorn, local S3 stand-in, Brave Browser; Linux/macOS scripts included |
| **Best for** | Computer-vision teams that want labelme's offline desktop workflow plus assignment, review, versioning and QA tracking on one machine |

### Quickstart (TL;DR)

**Prerequisites:** Windows 10/11 (PowerShell), Python 3.11 and [`uv`](https://docs.astral.sh/uv/) (or standard `venv`/`pip`). Docker is optional. Full details, alternatives and environment variables are in [Installation](#installation).

```powershell
# 1. Clone the monorepo (keep both folders as siblings)
git clone https://github.com/Sidtyagi001/LabelmeUp.git
cd LabelmeUp

# 2. Install the platform
cd platform-proto
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.\start.bat
# Open http://127.0.0.1:8000/login — default admin: admin@koi.com / admin123

# 3. Install and launch labelme-batch (second terminal at repo root; or from platform-proto use: cd ..\labelme-batch)
cd labelme-batch
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip install --python .venv\Scripts\python.exe opencv-python-headless
uv pip install --python .venv\Scripts\python.exe "onnxruntime==1.19.2"
.\run.bat
```

Use the **Platform** menu in labelme to log in, load assignments and project labels, and submit work; use the **Batch** menu for multi-frame operations. See [Running LabelmeUp](#running-labelmeup) and the [Usage Guide — A to Z](#usage-guide--a-to-z) for the full workflow.

---

## Screenshots

> **Real captures of `v0.2-proto`** from an isolated, seeded local demo (demo accounts `@labelmeup.demo`, sample labelme images and generated sample MP4s) running against a temporary SQLite database and local S3 stand-in. No production data is shown.

### labelme desktop in action

<p align="center">
  <img src="docs/assets/screenshots/labelme-desktop.png" alt="labelme-batch desktop client showing polygon annotations on a shelf image, label list, polygon labels, file list, and the Batch and Platform menus" width="100%">
</p>
<p align="center">
  <sub><strong>labelme-batch desktop</strong> — the familiar labelme 5.4.1 annotation canvas with project labels, polygon labels, multi-frame file list, and the added <strong>Batch</strong> and <strong>Platform</strong> menus.</sub>
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/labelme-batch-menu.png" alt="labelme Batch menu with copy, delete, apply label, continuity, duplicate detection, quality report, organize dataset and padding actions" width="100%">
      <br>
      <strong>Batch menu — 15 multi-frame actions</strong><br>
      <sub>Copy/delete/apply labels across frames, continuity checks, duplicate detection, label validation, dataset organization, frame/dataset quality reports and match padding.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/labelme-platform-menu.png" alt="labelme Platform menu with login, open dashboard, refresh assignments, download video, extract frames, load project labels, submit annotations, upload dataset package and offline queue actions" width="100%">
      <br>
      <strong>Platform menu — 11 workflow actions</strong><br>
      <sub>Log in, open the dashboard, fetch assignments, download videos, extract frames, load project labels, submit legacy annotations, upload canonical dataset packages and manage the offline queue.</sub>
    </td>
  </tr>
</table>

### Admin dashboard & data intake

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/admin-dashboard.png" alt="LabelmeUp Admin panel showing project stats, user management with roles and lead scope, and projects and label lists" width="100%">
      <br>
      <strong>Admin panel</strong><br>
      <sub>Project stats, user management, role and lead scoping, annotation/classification project setup, ordered labels and flags, legacy video import.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/admin-intake.png" alt="LabelmeUp data intake section with link paste, file upload, raw S3 path scanning and a unified filterable data item list" width="100%">
      <br>
      <strong>Unified data intake</strong><br>
      <sub>Paste S3/object keys, upload files, configure raw S3 prefixes with optional auto-scan, and filter deduplicated data items by project, kind, source, status or SHA-256.</sub>
    </td>
  </tr>
</table>

### Lead dashboard, review loop & upload checks

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/lead-dashboard.png" alt="LabelmeUp Lead dashboard showing scoped project stats and a data intake assignment table with annotator assign controls" width="100%">
      <br>
      <strong>Lead dashboard</strong><br>
      <sub>Scoped project stats, one-click launch into labelme, and atomic assignment of intake items to annotators.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/lead-review.png" alt="LabelmeUp Lead review sections showing legacy submissions, canonical dataset package review with version badges and rejection reasons, and QA push jobs" width="100%">
      <br>
      <strong>Submissions, dataset package review & QA push</strong><br>
      <sub>Approve or reject legacy submissions and canonical dataset packages with required reasons; rejected work returns as v + 1; approved work is copied by tracked QA jobs with per-item status and retry.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/lead-upload-check.png" alt="LabelmeUp Upload check screen with check templates, annotator and project selectors, and S3 list-only results showing found and missing uploads plus unmatched objects" width="100%">
      <br>
      <strong>Upload checks</strong><br>
      <sub>List-only S3 prefix checks for expected annotator uploads, grouped by project, with found/missing status and unmatched-object reporting.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/storage-configs.png" alt="LabelmeUp Storage configurations page showing global and project-scoped S3-compatible endpoints, buckets, masked secrets, default routing and test buttons" width="100%">
      <br>
      <strong>Storage configurations</strong><br>
      <sub>Global and per-project S3-compatible endpoints with encrypted secrets, annotation/raw/QA buckets, default routing and connection tests.</sub>
    </td>
  </tr>
</table>

### Annotator dashboard & dataset packages

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/annotator-dashboard.png" alt="LabelmeUp Annotator dashboard showing work summary, rejected submissions needing revision with lead comments, assigned data items and progress reports" width="100%">
      <br>
      <strong>Annotator dashboard</strong><br>
      <sub>Own work summary, rejection reasons and lead comments that need a revision, assigned data items with download actions, and per-dataset frame progress reports.</sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/screenshots/annotator-batches.png" alt="LabelmeUp Annotator dataset upload section with package upload controls, version history, rejection reasons and legacy video assignment statuses" width="100%">
      <br>
      <strong>Dataset packages & assignment history</strong><br>
      <sub>Upload a folder or canonical zip, resume split parts, track submitted/rejected/approved versions and review reasons, and download assigned videos.</sub>
    </td>
  </tr>
</table>

---

## Table of Contents

- [What is LabelmeUp?](#what-is-labelmeup)
  - [LabelmeUp vs. plain labelme](#labelmeup-vs-plain-labelme)
  - [At a Glance (Key Facts)](#at-a-glance-key-facts)
  - [Quickstart (TL;DR)](#quickstart-tldr)
- [Screenshots](#screenshots)
- [Why LabelmeUp?](#why-labelmeup)
- [Feature Overview](#feature-overview)
  - [Platform Backend & Browser Dashboards](#platform-backend--browser-dashboards)
  - [labelme-batch Desktop Client](#labelme-batch-desktop-client)
  - [Shared Canonical Dataset Packaging](#shared-canonical-dataset-packaging)
- [Architecture](#architecture)
  - [High-Level Diagram](#high-level-diagram)
  - [Components & Data Flow](#components--data-flow)
  - [Roles & Visibility](#roles--visibility)
  - [Status Lifecycles](#status-lifecycles)
  - [Storage Key Layout](#storage-key-layout)
  - [Data Model](#data-model)
  - [Security Model](#security-model)
  - [How Local Mode Works](#how-local-mode-works)
- [Repository Structure](#repository-structure)
- [Requirements](#requirements)
- [Installation](#installation)
  - [1. Clone the Repository](#1-clone-the-repository)
  - [2. Platform Virtual Environment](#2-platform-virtual-environment)
  - [3. labelme-batch Virtual Environment](#3-labelme-batch-virtual-environment)
  - [4. Environment Configuration](#4-environment-configuration)
  - [5. Storage: Local Stand-in vs MinIO/Docker](#5-storage-local-stand-in-vs-miniodocker)
- [Running LabelmeUp](#running-labelmeup)
  - [Start the Platform](#start-the-platform)
  - [Stop / Reset / Seed](#stop--reset--seed)
  - [Demo Logins](#demo-logins)
  - [Start labelme-batch](#start-labelme-batch)
  - [Register the `labelme-platform://` Launcher](#register-the-labelme-platform-launcher)
- [Usage Guide — A to Z](#usage-guide--a-to-z)
  - [Step 1 — Admin Setup](#step-1--admin-setup)
  - [Step 2 — Storage Configs](#step-2--storage-configs)
  - [Step 3 — Data Intake & Assignment](#step-3--data-intake--assignment)
  - [Step 4 — Upload Checks](#step-4--upload-checks)
  - [Step 5 — Annotator Workflow](#step-5--annotator-workflow)
  - [Step 6 — Legacy Video Annotation in labelme](#step-6--legacy-video-annotation-in-labelme)
  - [Step 7 — Dataset Package Upload from labelme](#step-7--dataset-package-upload-from-labelme)
  - [Step 8 — Dataset Package Upload from Browser](#step-8--dataset-package-upload-from-browser)
  - [Step 9 — Lead Review, Rejection & Versioning](#step-9--lead-review-rejection--versioning)
  - [Step 10 — Push Approved Data to QA](#step-10--push-approved-data-to-qa)
  - [Step 11 — Dashboard ↔ labelme Launch Handoff](#step-11--dashboard--labelme-launch-handoff)
  - [Step 12 — Offline Queue & Retry](#step-12--offline-queue--retry)
- [labelme Batch Menu — Complete Feature Reference](#labelme-batch-menu--complete-feature-reference)
- [labelme Platform Menu — Complete Feature Reference](#labelme-platform-menu--complete-feature-reference)
- [API Reference Summary](#api-reference-summary)
- [Canonical Package & Review Archive Formats](#canonical-package--review-archive-formats)
- [Testing & Verification](#testing--verification)
- [Local Mode Deep Dive — Files, Startup & Backup](#local-mode-deep-dive--files-startup--backup)
- [Production Deployment Guide](#production-deployment-guide)
  - [Target Production Architecture](#target-production-architecture)
  - [1. Database](#1-database)
  - [2. Object Storage & CORS](#2-object-storage--cors)
  - [3. Secrets & Encryption](#3-secrets--encryption)
  - [4. Authentication, HTTPS & Browser Security](#4-authentication-https--browser-security)
  - [5. Background Jobs & Large Files](#5-background-jobs--large-files)
  - [6. Application Serving & Scaling](#6-application-serving--scaling)
  - [7. Observability, Backups & Compliance](#7-observability-backups--compliance)
  - [8. Desktop Client Distribution](#8-desktop-client-distribution)
  - [9. Production Readiness Checklist](#9-production-readiness-checklist)
- [Quick Answers (FAQ)](#quick-answers-faq)
- [Troubleshooting & FAQ](#troubleshooting--faq)
- [What Remains Unverified](#what-remains-unverified)
- [Known Limitations](#known-limitations)
- [Documentation Map](#documentation-map)
- [Credits, Upstream & License](#credits-upstream--license)

---

## Why LabelmeUp?

Most annotation tools are either:

- a single-user desktop editor with no review/QA workflow, or
- a cloud service requiring accounts, internet access and external object storage.

**LabelmeUp sits in the middle.** It gives annotators the familiar, offline **labelme** desktop experience, while adding a centralized local server that manages:

- users, projects, labels, flags and datasets;
- video download URLs, data intake and assignments;
- review, rejection reasons, immutable versions and revision loops;
- canonical dataset packages with deterministic bytes and split uploads;
- encrypted per-project storage configurations;
- tracked QA push jobs into downstream buckets; and
- dashboard ↔ desktop one-time token launch handoffs.

It works **without internet access, without AWS/Wasabi and without Docker** by using a bundled local S3-compatible stand-in. When you are ready, the same backend can be pointed at MinIO, AWS S3 or Wasabi with configuration and per-project storage profiles.

### Key strengths

- **Local-first / offline-capable** — SQLite, local filesystem S3 stand-in, desktop client with offline queues.
- **Real human review loop** — rejection reasons, immutable version history, version + 1 resubmission.
- **Two annotation paths** — legacy labelme video/submission workflow **and** modern canonical dataset-package upload.
- **Browser or desktop uploads** — upload datasets from `/annotator` in the browser or from labelme's `Platform` menu.
- **Crash-safe desktop actions** — every labelme action is guarded and shows a message instead of crashing.
- **Encrypted storage configs** — S3 secrets encrypted at rest with Fernet; never returned to browser or labelme.
- **Role-based access** — admin / lead / annotator enforced server-side; ownership and lead-project scoping.
- **S3 list-only upload checks** — verify expected prefix uploads without shelling out or downloading files.
- **QA pipeline** — copy approved legacy submissions and approved dataset batches to downstream storage with per-item retry.
- **Production migration path** — swap SQLite → PostgreSQL, local S3 → S3/Wasabi, env secrets → KMS/Vault, and synchronous jobs → worker queue.

---

## Feature Overview

### Platform Backend & Browser Dashboards

The platform lives in [`platform-proto/`](platform-proto/).

#### Roles

| Role | Dashboard | Main Responsibilities |
|------|-----------|-----------------------|
| **Admin** | `/admin`, `/storage` | Create/deactivate users, reset passwords, create annotation or classification projects, manage ordered labels/flags, assign project leads, import legacy video links, unified data intake, view all stats and audit log, manage storage configs. |
| **Lead** | `/lead`, `/storage` | See own/shared projects and annotators, view project stats, assign videos and data items, manage check templates and run upload checks, review/reject/approve submissions and dataset batches, bulk download review archives, push approved data to QA, manage storage configs. |
| **Annotator** | `/annotator` | See only own assignments/data items, download presigned source files, mark work in progress, view summary/progress/rejections/version history, submit legacy annotation zips, upload canonical dataset packages (split parts, resume, versioning), report frame progress. |

#### Admin features

- User management: create, update role/active/password, soft-delete, last-admin protection.
- Project management: `annotation` projects with ordered label lists; `classification` projects with ordered flag lists; labels/flags cannot be mixed across project types.
- Project owner (`lead_id`) assignment; projects without a lead are visible to all leads.
- Legacy video link import (`.mp4/.avi/.mov/.mkv/.webm/.m4v`), URL-hash dedupe, validation, sample-video seeding.
- **Unified data intake (I2):**
  - paste links for a project;
  - request a presigned upload URL for an image or annotated `.zip`;
  - register uploaded data with type/size/SHA-256/zip-entry metadata;
  - create raw-source bucket/prefix entries and scan S3 with boto3 ListObjectsV2;
  - inspect a unified data-item list with project/status/source/kind filters;
  - optional periodic auto-scan for raw sources.
- Project stats: pending/assigned/downloaded/in-progress/submitted/approved/rejected counts.
- Audit log API (`GET /api/admin/audit`).
- Shared storage-config management with leads.

#### Lead features

- Visibility scoping: sees only projects they own or unassigned-owner projects, and annotators/data/reviews/QA jobs in their scope; hidden resources return **404**.
- Stats endpoint scoped to visible projects.
- Atomic video assignment and data-item assignment (`UPDATE ... WHERE status='unassigned'`); conflicts return **409**.
- Legacy video workflow: assignment, submission filters, review approve/reject (rejection reason required), offline bulk download zip, QA push + retry.
- Check templates:
  - template prefix validation with exactly one `{annotator}` and one `{date}`;
  - relative forward-slash paths only; traversal, `.`/`..`, `//`, control chars, `:`, unknown/malformed placeholders and empty segments rejected;
  - annotator slug = sanitized lowercase email local-part; date = `YYYY-MM-DD`.
- Upload check: S3 **list-only** scan per annotator/date/template, grouped by project (`(?:^|/)project_<id>(?:/|$)`), unmatched objects reported; never uses shell commands.
- Dataset batch review:
  - filter by annotator, project, status, date range;
  - inspect frames, parts, manifest, client manifest, version, rejection reason, reviews;
  - single presigned package download;
  - bulk side-by-side deterministic review zip;
  - approve/reject (reason required, double review 409).
- QA push includes approved legacy submissions **and** approved dataset batches.
- Storage-config CRUD/test/default with admin-identical access.

#### Annotator features

- Own video assignments and data items only; foreign IDs return 404.
- Summary endpoint: total counts, per-project breakdown, rejected revisions with lead comments, progress reports.
- Version history per video assignment.
- Presigned video download and data-item download; `assigned -> downloaded` transition.
- Mark in-progress and submit legacy annotation versions with idempotency keys.
- Frame progress reporting (upsert per annotator/project/date/dataset).
- Browser dataset upload:
  - choose a folder of images + labelme JSONs or a canonical `.zip`;
  - browser packages folder into canonical deterministic STORE zip and computes SHA-256 with WebCrypto;
  - splits by upload limits, requests presigned PUT URLs, uploads parts, registers each part, completes merge, submits;
  - resumes matching `partial`/`complete` batches and creates version + 1 after rejection.
- Batch history with statuses, frames, parts, versions and rejection reason.

#### Storage configuration system

- **Scope:** `global` or `project`.
- **Defaults:** one global default; a project can override via `set-default` or `PUT /api/projects/{id}/default-storage`; clearing project default falls back to global default.
- **Fields:** endpoint, public endpoint, annotation bucket, raw bucket, QA bucket, access key, secret key, region.
- **Encryption:** `secret_key_encrypted` stored with Fernet using `FERNET_KEY`; API responses expose only `has_secret` / `secret_key_set`.
- **Access:** admin + lead identical create/edit/list/test/default; annotator 403; anonymous 401.
- **Effective config** drives legacy submission presigns, data intake raw bucket, dataset part/final buckets, single/bulk downloads, and QA source/destination buckets.

#### Launch tokens & protocol

- `POST /api/launch/tokens` returns plaintext one-time token once plus:
  - `launch_url`: `/launch/<token>` for browser dashboard launch;
  - `protocol_url`: `labelme-platform://launch?server=...&token=...&action=...`.
- Only SHA-256 hash stored; default TTL `300` seconds (allowed 10–1800).
- Atomic single-use consumption; replay/expired/inactive returns 401.
- Role/action matrix:
  - admin → `dashboard`;
  - lead → `review`, `dashboard`;
  - annotator → `annotate`, `dashboard`.
- Optional `data_item_id` / `upload_batch_id` validated for visibility.
- `/launch/<token>` accepts only `dashboard` tokens, is `no-store`/`no-referrer`, stores session in browser `localStorage` and redirects by role.
- Launch pages and audit logs never contain the plaintext token.

#### QA push

- Lead creates a QA job for one annotator and optional date range.
- Collects:
  - approved legacy submissions; and
  - approved upload batches.
- Copies files server-side into effective QA bucket; tracks per-item source bucket/key, destination bucket/key, status, error.
- Batch QA items have `submission_id = null`, `upload_batch_id`, `part_number = null`.
- Failed job can be retried; only non-copied items are attempted; attempts increment.
- Duplicate retry on completed job returns 409.

#### Audit

Audit actions cover auth, users, projects, labels/flags, legacy import/assign/download/in-progress/submission/review/QA, storage config create/update/test/default, project default storage, data intake/raw sources/scans, data assignments, check templates, upload checks, upload batch create/part register/merge/submit/review/downloads, progress reports and launch token actions.

---

### labelme-batch Desktop Client

`labelme-batch/` is based on **labelme v5.4.1** (branch ancestry `batch-features`) with two added top-level menus: **Batch** and **Platform**.

It preserves normal labelme drawing/saving behavior while adding:

- **Batch menu (15 actions)** — batch copy/delete/apply-label across frames, continuity checks, duplicate detection/inspector, label validation, dataset organization, frame quality and dataset quality reports, and match-padding control.
- **Platform menu (11 actions)** — login, dashboard launch, assignments, presigned video download, OpenCV frame extraction, project label loading, legacy annotation submission, canonical dataset package upload, offline queue retry and queue status.
- **Crash safety** — every added menu action runs inside guarded try/except and reports via `QMessageBox`; no unhandled exception escapes a menu action.
- **Safe file writes** — batch write operations create timestamped backups in `<folder>/.labelme_batch_backup/`, write atomically via temp file + `os.replace`, validate reload, and offer dry-run/confirm.
- **Offline capability** — both legacy submission zips and canonical dataset packages are queued when the server is unreachable and retried with stable idempotency keys on next login/retry.
- **Protocol launcher** — consumes `labelme-platform://` launch URLs via `--platform-launch URL` and can register itself under `HKCU\Software\Classes\labelme-platform`.

#### Feature list — `Platform` menu

| Action | Purpose |
|--------|---------|
| **Login...** | Prompts server URL, email, password. JWT kept only in memory. Loads assignments and retries queued offline work. |
| **Open Dashboard** | Requests one-time dashboard launch token, opens `/launch/<token>` in default browser. |
| **Logout** | Clears session/user/work selection from memory. |
| **Refresh My Assignments** | Fetches own video assignments (ID, project, video, status, latest submission, rejection reason). |
| **Download Selected Video...** | Presigned GET into `~/.labelme_platform/videos/<assignment>_<file>`; moves `assigned -> downloaded`. |
| **Extract Frames...** | Extracts every Nth frame via OpenCV into `~/.labelme_platform/work/assignment_<id>/`, then opens that folder in labelme. |
| **Load Project Labels** | Loads current project labels into labelme's label dialog/list/config. |
| **Submit Annotations...** | Zips all labelme JSONs + manifest, uploads via presigned PUT, registers idempotently. Handles rejected → v+1 resubmission. |
| **Upload Dataset Package...** | Packages work folder into canonical `labelme-dataset-v1`, asks project/date/dataset, splits/uploads/registers parts, completes/submits merged batch. Falls back to offline dataset queue. |
| **Retry Offline Queue** | Retries legacy submission zip queue and dataset package queue immediately. |
| **Queue Status** | Lists queued offline submissions and dataset packages with project/dataset/date/key details. |

#### Feature list — `Batch` menu

| # | Action | What it does |
|---|--------|--------------|
| 1 | **Copy Annotations to Upcoming Frames** | Copy selected shapes to later frames in the opened image list if not already matching. |
| 2 | **Copy Annotations to All Frames** | Copy selected shapes to every other opened frame. |
| 3 | **Copy Annotations to Selected Frames...** | Choose target frames with a checkbox dialog. |
| 4 | **Restore Annotations to Deleted Frames** | Copy selected shapes back into frames affected by the last delete operation. |
| 5 | **Delete Matching Annotations from Upcoming Frames** | Dry-run and delete shapes matching selected geometry/label in later frames. |
| 6 | **Delete Matching Annotations from All Frames** | Dry-run and delete matching shapes across all frames. |
| 7 | **Apply Label to Matching Shapes in All Frames...** | Rename matching shapes to a chosen label in all frames. |
| 8 | **Check Annotation Continuity...** | Detect frames missing selected static annotation(s), with options to paste continuity. |
| 9 | **Detect Duplicate Annotations (All Frames)...** | Scan all frames, open duplicate inspector (double-click to jump/select), optionally delete duplicates in bulk. |
| 10 | **Validate Labels Against Labels File...** | Validate every shape label against a labels `.txt` file and show a report dialog. |
| 11 | **Organize Dataset: Separate Files...** | Dry-run/confirm moving images to `Images/` and JSONs to `Jsons/`. |
| 12 | **Organize Dataset: Combine Files...** | Move files from `Images/`/`Jsons/` back to parent folder. |
| 13 | **Evaluate Current Frame Quality** | Compare current frame with previous frame; classify motion (static/tiny/small/medium/large or similar thresholds dialog). |
| 14 | **Generate Dataset Quality Report...** | Analyze frame-to-frame motion over all opened frames and present a dataset quality report. |
| 15 | **Set Match Padding (px)...** | Set geometry matching padding (default 10 px, range 0–100). |

> The Batch menu is a hardened native reimplementation of the user's standalone reference script. The reference file remains read-only and is never imported or run by the app.

---

### Shared Canonical Dataset Packaging

Both the browser dashboard and labelme use the same deterministic package format implemented in `platform-proto/shared/packaging.py` (Qt-free, stdlib only).

- Format id: **`labelme-dataset-v1`**
- Zip layout:
  - root `manifest.json`
  - `<dataset_slug>/<relative_paths...>`
- Fixed zip timestamp: `2020-01-01 00:00:00`
- Entries sorted; JSON serialized deterministically; images and annotation JSONs only.
- Supported image extensions: `.jpg`, `.jpeg`, `.png`, `.bmp`, `.webp`, `.tif`, `.tiff`.
- Every annotation JSON must contain a `shapes` list and `imagePath`; its referenced image must exist in the package.
- Annotation `imagePath` is rewritten relative to the annotation JSON location.
- Validation rejects:
  - path traversal, absolute paths, backslashes, drive letters, colons, control characters, empty/`.`/`..` segments;
  - duplicate/zip-slip entries, corrupt zips, oversized packages (limits: 10,000 files, 1 GiB uncompressed, 16 MiB per JSON, path length 320);
  - missing images/annotations, unsupported files, malformed JSON.
- `manifest.json` fields:
  - `format`, `dataset_name`, `dataset_slug`, `folder`;
  - `image_count`, `annotation_count`, `file_count`;
  - `metadata` (source/client metadata);
  - `files`: sorted list with `path`, `archive_path`, `kind`, `size`, `sha256`, and annotation details.
- Package bytes are split into ordered parts (`max_part_bytes` default 8 MiB, e2e uses 400 bytes).
- Server stores part objects, verifies size/SHA-256/key/idempotency, merges parts `1..N` sequentially, validates the merged canonical zip, stores final zip, and records merged manifest metadata (package summary, part checksums, frame counts, client manifest).

**Upload batch lifecycle:**

```text
partial -> complete -> submitted -> approved
                                  \-> rejected -> (new batch version+1)
```

- `complete` and `submit` are idempotent.
- Any active/approved duplicate for the same `(annotator, project, date, dataset_name)` returns 409; rejected lets client create next version.
- Part keys:
  ```text
  uploads/annotator_<aid>/date_<YYYY-MM-DD>/project_<pid>/batch_<bid>/dataset_<slug>/v<version>/part_<n:05d>.part
  ```
- Final package key:
  ```text
  annotator_<aid>/date_<YYYY-MM-DD>/project_<pid>/dataset_<slug>/batch_<bid>_v<version>.zip
  ```
- Review merged archive format: **`labelme-review-merged-v1`**:
  ```text
  manifest.json
  <folder_label>/manifest.json
  <folder_label>/<dataset_slug>/...
  ```
  Duplicate folder labels get `_2`, `_3`, etc. Root manifest contains `format`, `metadata`, `folders` summaries and sorted `files`.

---

## Architecture

### High-Level Diagram

```mermaid
flowchart LR
    subgraph Clients["Clients"]
        A["Admin browser<br/>/admin + /storage"]
        L["Lead browser<br/>/lead + /storage"]
        N["Annotator browser<br/>/annotator"]
        LM["labelme-batch desktop<br/>Batch menu + Platform menu"]
        QA["QA / downstream consumer"]
    end

    subgraph Platform["platform-proto — FastAPI + SQLite"]
        API["JWT auth + role checks<br/>REST API + static HTML/JS"]
        DB[("SQLite<br/>data/platform.db")]
        PKG["Shared packaging + validation<br/>upload batch merge/review"]
        JOB["QA push jobs<br/>tracked copy + retry"]
        API --> DB
        API --> PKG
        API --> JOB
    end

    subgraph Storage["S3-compatible object storage"]
        RAW[("raw bucket<br/>source-videos / per-project")]
        ANN[("annotation bucket<br/>annotations / per-project")]
        QAB[("QA bucket<br/>qa-reviewed / per-project")]
    end

    A --> API
    L --> API
    N --> API
    LM -->|"login, assignments, submit,<br/>dataset package parts"| API
    API -->|"presigned GET/PUT"| RAW
    API -->|"presigned GET/PUT + server reads"| ANN
    API -->|"server-side copy / download"| QAB
    PKG -->|"read parts / write final"| ANN
    JOB -->|"copy approved"| QAB
    QAB -.-> QA
```

### Components & Data Flow

1. **Browser pages** are plain HTML/CSS/JS served by FastAPI — no frontend build step.
2. **labelme-batch** is a Python/Qt desktop app using labelme's own `LabelFile`, `Shape`, widgets and JSON schema.
3. **Backend** owns auth, role checks, asset metadata, state transitions, storage configs, package validation/merge and QA copy jobs.
4. **Storage** holds actual object bytes. Clients only receive short-lived presigned URLs for a single object; storage credentials stay server-side.
5. **SQLite** stores application state in `platform-proto/data/platform.db` by default.
6. **`scripts/local_s3.py`** is a local S3-compatible stand-in used when Docker/MinIO is unavailable. It supports bucket create/head, object PUT/GET/HEAD/DELETE, server-side copy, ListObjectsV2 and path-style presigned URLs.
7. **`docker-compose.yml`** provides MinIO (`:9000` API, `:9001` console) plus a one-shot `mc` container creating the three buckets when Docker is available.
8. **Shared packaging** in `platform-proto/shared/packaging.py` is loaded by both server and labelme (with `PLATFORM_PROTO_ROOT` fallback).
9. **QA push** runs inside the API request in this prototype and records per-item results.

### Roles & Visibility

- Authentication: JWT HS256 in `Authorization: Bearer <token>`.
- Passwords: bcrypt via passlib.
- Missing/invalid/expired token or inactive user → **401**.
- Wrong role → **403**.
- Annotators: only own assignments/data items/batches; foreign IDs → **404**.
- Leads: only own projects or projects with `lead_id = NULL`; hidden projects/annotators/data/reviews/batches return **404** and are omitted from lists.
- Admin: full administrative access; admin still cannot call lead/annotator-only endpoints unless role allowed (usually 403).
- Storage configs: admin and lead share identical access; annotator 403.
- QA push and upload checks require lead role.

### Status Lifecycles

#### Legacy video assignment

```text
unassigned -> assigned -> downloaded -> in_progress -> submitted -> approved
                                                   \-> rejected -> in_progress -> submitted (version + 1)
```

- Approved is final for download/in-progress/submission/review.
- Rejected keeps its rejection reason; resubmission creates version + 1.

#### Legacy submission

- Immutable versions `1..N` per assignment.
- Review only on `submitted`; concurrent/double review conflict 409.
- Rejection requires non-empty comment.

#### Data item

```text
unassigned -> assigned -> downloaded
```

- Assign atomically via lead; duplicate assignment 409.
- Download presign flips `assigned -> downloaded`.

#### Dataset upload batch

```text
partial -> complete -> submitted -> approved | rejected
```

- Parts are registered individually; complete requires contiguous `1..N`.
- Rejected permits next version; complete/submit APIs are idempotent.

#### QA job

- `pending` -> `completed` or `failed` after attempt.
- Retry allowed on failed/pending; only non-copied items attempted; completed retry 409.

### Storage Key Layout

| Object | Bucket | Key |
|--------|--------|-----|
| Legacy video source | raw/source | configured key, e.g. `seed/seed_001.mp4` |
| Admin data upload | effective raw bucket | `uploads/p<project_id>/...` generated by backend |
| Legacy submission package | effective annotation bucket | `p<project_id>/v<video_id>/a<assignment_id>/v<version>.zip` |
| Dataset batch part | effective annotation bucket | `uploads/annotator_<aid>/date_<date>/project_<pid>/batch_<bid>/dataset_<slug>/v<version>/part_<n:05d>.part` |
| Dataset batch final zip | effective annotation bucket | `annotator_<aid>/date_<date>/project_<pid>/dataset_<slug>/batch_<bid>_v<version>.zip` |
| Legacy QA copy | effective QA bucket | `annotator_<aid>/date_<date>/project_<pid>/video_<vid>/submission_<sid>_v<ver>.zip` |
| Batch QA copy | effective QA bucket | `annotator_<aid>/date_<date>/project_<pid>/batch_<bid>/dataset_<slug>/batch_<bid>_v<version>.zip` |
| Upload-check manual example | configured bucket | template prefix e.g. `manual/{annotator}/{date}/project_<pid>/...` |

### Data Model

Legacy tables:

- `users`, `projects`, `labels`, `videos`, `assignments`, `submissions`, `reviews`, `audit_log`, `qa_jobs`, `qa_job_items`.

Iteration 2 additions / extensions:

- `Project.type` (`annotation` / `classification`), `Project.default_storage_config_id` (nullable integer to avoid SQLite FK cycle).
- `ProjectFlag` (ordered classification flags).
- `StorageConfig` (encrypted S3 credentials, global/project scope, default flags).
- `DataItem`, `DataAssignment`, `RawSource`.
- `CheckTemplate`.
- `UploadBatch`, `UploadBatchPart`, `UploadBatchReview`.
- `ProgressReport`.
- `LaunchToken` (SHA-256 token hash only).
- `qa_job_items` extended with `upload_batch_id`, `part_number`, nullable `submission_id`.

Legacy SQLite databases are migrated in place on startup/init with nullable columns retained for compatibility.

### Security Model

Implemented in this prototype:

- bcrypt password hashing, JWT auth, role checks and ownership checks on every endpoint.
- Lead project/annotator scoping; hidden objects 404.
- S3 secrets never sent to browser or labelme; only single-object presigned GET/PUT URLs.
- Storage-config secrets Fernet-encrypted at rest; APIs return only presence flags.
- One-time launch tokens stored as SHA-256 hash; atomic single-use; short TTL; no-store/no-referrer launch page.
- Upload part verification: exact storage key, size, SHA-256, contiguous merge, canonical package validation, zip-slip/path traversal defense.
- Check-template validation blocks traversal/unsafe placeholders before S3 list calls.
- QA copy uses server-side boto3; no shell commands; per-item errors recorded.
- Every added labelme action is crash-guarded.

Important prototype caveats:

- Default `.env` values (JWT secret, admin password, example `FERNET_KEY`) are dev-only.
- Local S3 stand-in does not validate signatures or enforce auth; never expose it to a network.
- Browser JWT is in `localStorage`; no HTTPS, CSP, CSRF hardening, refresh rotation, rate limiting or MFA in prototype mode.
- Real deployment must add TLS reverse proxy, secret manager/KMS, secure cookies/headers, network isolation and strict bucket CORS/policies.

### How Local Mode Works

“Local mode” means everything runs on one machine without cloud accounts or Docker:

1. `platform-proto/start.bat` / `scripts/start.ps1`:
   - checks `.venv`; copies `.env.example` to `.env` if missing;
   - tries Docker/MinIO (`docker compose up -d`);
   - if Docker is unavailable, starts **`platform-proto/scripts/local_s3.py`** on `127.0.0.1:9000`, storing objects under `.local-s3/`;
   - runs `scripts/init_buckets.py` to ensure `source-videos`, `annotations`, `qa-reviewed`;
   - starts **uvicorn** on `127.0.0.1:8000`;
   - opens `http://127.0.0.1:8000/login` in the browser (unless `-NoBrowser`).
2. Backend reads `.env` from `platform-proto/` (does not override existing environment variables) plus defaults.
3. SQLite DB lives at `platform-proto/data/platform.db`.
4. Runtime logs/PIDs live in `platform-proto/.run/`.
5. `labelme-batch` runs from its own venv on the same machine and talks to `http://127.0.0.1:8000`.
6. Offline queue files live under `%USERPROFILE%\.labelme_platform\queue\` (legacy zips + `datasets/` batch records/packages).
7. Optional local launcher registration only touches `HKCU\Software\Classes\labelme-platform` for the current user.

No internet is required at runtime. Python packages must be installed once.

---

## Repository Structure

```text
LabelmeUp/                              # GitHub repo root (monorepo)
├── README.md                           # this complete guide
├── LICENSE                             # GPL-3.0 (inherited from labelme)
├── .gitignore                          # root ignore rules
├── docs/assets/                        # README hero banner + real screenshots
│   ├── hero-banner.png
│   └── screenshots/                    # labelme desktop + platform dashboard captures
├── platform-proto/                     # FastAPI backend + browser dashboards
│   ├── start.bat / stop.bat / reset.bat
│   ├── start.sh / stop.sh / reset.sh
│   ├── docker-compose.yml              # MinIO + mc bucket init (if Docker)
│   ├── requirements.txt
│   ├── .env.example
│   ├── scripts/
│   │   ├── start.ps1 / stop.ps1 / reset.ps1
│   │   ├── local_s3.py                 # offline S3-compatible stand-in + CORS
│   │   ├── init_buckets.py
│   │   ├── seed_videos.py
│   │   └── envload.py
│   ├── backend/
│   │   ├── app/
│   │   │   ├── main.py config.py db.py models.py schemas.py security.py storage.py
│   │   │   └── routers/
│   │   │       ├── auth.py admin.py common.py intake.py
│   │   │       ├── storage_configs.py lead.py lead_tools.py
│   │   │       ├── annotator.py review.py upload_batches.py launch.py
│   │   └── static/
│   │       ├── login.html admin.html lead.html annotator.html storage.html
│   │       └── app.js styles.css
│   ├── shared/
│   │   └── packaging.py                # canonical zip/review-merge helpers
│   ├── tests/                          # 52 pytest tests
│   ├── e2e/
│   │   └── e2e_test.py                 # isolated live v0.1 + I2 story
│   ├── seed/                           # sample links / generated videos
│   └── docs/
│       ├── API.md DECISIONS.md PROGRESS.md VERIFY.md MANUAL_TEST.md
├── labelme-batch/                      # labelme 5.4.1 + Batch + Platform menus
│   ├── run.bat / run.sh
│   ├── requirements.txt / setup.py / LICENSE (upstream GPL-3.0)
│   ├── labelme/
│   │   ├── app.py __main__.py ...      # upstream labelme
│   │   ├── batch/
│   │   │   ├── core.py                 # Qt-free batch logic
│   │   │   └── ui.py                   # Batch menu/actions/dialogs
│   │   └── platform/
│   │       ├── api.py                  # stdlib urllib client + upload endpoints
│   │       ├── workflow.py             # frame extraction, legacy zip/queue
│   │       ├── batch_upload.py         # canonical packaging/split/offline queue
│   │       ├── launcher.py             # protocol URL/Windows HKCU registration
│   │       └── ui.py                   # Platform menu/controller
│   ├── reference/                      # read-only original reference script
│   ├── tests/
│   │   ├── batch/                      # Batch core/UI tests
│   │   ├── labelme_tests/              # upstream labelme tests
│   │   ├── platform_integration/       # platform/batch/launcher tests
│   │   ├── smoke_mainwindow.py
│   │   ├── smoke_platform.py
│   │   └── platform_live_flow.py       # headless controller helper for e2e
│   └── docs/
│       ├── PLATFORM.md PROGRESS.md VERIFY.md FEATURES.md
│       ├── DECISIONS.md MANUAL_TEST.md
└── ...
```

---

## Requirements

### Required

- **Windows 10/11** for full launcher/registry and `start.bat`/`start.ps1` flow (PowerShell 5.1+); Linux/macOS shell scripts are also present.
- **Python 3.11** (tested with CPython 3.11.16 via `uv`).
- **`uv`** (recommended) or standard `venv`/`pip`.
- Disk space for two virtual environments and sample data (labelme examples are ~33 MB in Git; venvs much larger).
- A modern browser (for dashboards; the author verified with Brave Browser installed on Windows).

### Optional

- **Docker Desktop / Docker Engine** for MinIO + `mc` via `docker-compose.yml`. If Docker is unavailable, `start.bat` automatically uses the local S3 stand-in.
- **Node.js** only for optional JavaScript syntax checks (`node --check`); not needed to run the app.
- **`labelme-batch` Python environment** needs `opencv-python-headless` for frame extraction. On Windows with PyQt5, `onnxruntime==1.19.2` is pinned in the tested environment to avoid a known access violation when newer onnxruntime is imported after Qt.

### No cloud/network requirement

- No AWS, Wasabi, GitHub, npm or CDN access is needed at runtime.
- Dashboards are served as static HTML/JS by the backend.
- `scripts/local_s3.py` is pure Python/FastAPI/boto3-compatible and persists objects locally.

---

## Installation

All commands below assume PowerShell on Windows unless noted. Run them from the repository root (the folder containing `platform-proto/` and `labelme-batch/`).

### 1. Clone the Repository

```powershell
git clone https://github.com/Sidtyagi001/LabelmeUp.git
cd LabelmeUp
```

Directory layout after clone must keep `platform-proto/` and `labelme-batch/` as siblings; the labelme package loader locates `platform-proto/shared/packaging.py` through the sibling path (or `PLATFORM_PROTO_ROOT`).

### 2. Platform Virtual Environment

```powershell
cd platform-proto
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
cd ..
```

`requirements.txt` includes: FastAPI, uvicorn, SQLAlchemy, boto3, python-jose[cryptography], passlib[bcrypt], python-multipart, pytest, httpx, opencv-python-headless and moto[server] (tests/local S3 mocks).

If `uv` is unavailable:

```powershell
cd platform-proto
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd ..
```

### 3. labelme-batch Virtual Environment

```powershell
cd labelme-batch
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip install --python .venv\Scripts\python.exe opencv-python-headless
# Recommended on Windows to avoid PyQt5 import-order crash with newer onnxruntime:
uv pip install --python .venv\Scripts\python.exe "onnxruntime==1.19.2"
cd ..
```

If the repo was cloned on Windows and upstream example symlinks appear as text pointers, replace them with real image copies or ignore them for your own data; the Platform flow does not depend on `examples/` contents. Tests under `tests/labelme_tests/data` are normal files in this repo snapshot.

### 4. Environment Configuration

`platform-proto/start.bat` copies `.env.example` → `.env` automatically if absent. For production/customization edit `platform-proto/.env`:

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_HOST` | `127.0.0.1` | Backend bind host (start scripts use `127.0.0.1` explicitly). |
| `APP_PORT` | `8000` | Backend port. |
| `DATABASE_URL` | `sqlite:///./data/platform.db` | SQLAlchemy DB URL; relative SQLite paths resolve under `platform-proto/`. |
| `JWT_SECRET` | `dev-secret-change-me` | HMAC signing secret for JWT. **Change in production.** |
| `JWT_EXPIRES_MINUTES` | `720` | JWT lifetime. |
| `FERNET_KEY` | example key | urlsafe base64 32-byte Fernet key for encrypting storage-config secrets. **Generate unique key for production.** |
| `LAUNCH_TOKEN_EXPIRES_SECONDS` | `300` | Launch token TTL (allowed 10–1800 in API). |
| `AUTO_SCAN_INTERVAL_SECONDS` | `300` | Background raw-source auto-scan interval. |
| `UPLOAD_PART_MAX_BYTES` | `8388608` (8 MiB) | Max bytes per split dataset upload part. |
| `ADMIN_EMAIL` | `admin@koi.com` | First admin email created on empty DB. |
| `ADMIN_PASSWORD` | `admin123` | First admin password. **Change in production.** |
| `S3_ENDPOINT` | `http://127.0.0.1:9000` | Storage endpoint backend uses. |
| `S3_PUBLIC_ENDPOINT` | same as `S3_ENDPOINT` | Endpoint used in presigned URLs given to clients. |
| `S3_KEY` | `minioadmin` | Default storage access key. |
| `S3_SECRET` | `minioadmin` | Default storage secret. Never sent to clients. |
| `S3_REGION` | `us-east-1` | SigV4 region. |
| `SOURCE_BUCKET` | `source-videos` | Default raw/source bucket. |
| `ANNOTATION_BUCKET` | `annotations` | Default annotation bucket. |
| `QA_BUCKET` | `qa-reviewed` | Default QA bucket. |
| `PRESIGN_EXPIRES` | `900` | Presigned URL lifetime in seconds. |
| `LOCAL_S3_DATA` | `./.local-s3` | Data directory for local S3 stand-in. |
| `LOCAL_S3_PORT` | `9000` | Local S3 stand-in port. |
| `LOCAL_S3_CORS_ORIGINS` | `http://127.0.0.1:8000,http://localhost:8000` | Comma-separated allowed browser origins for presigned PUT/GET CORS. |

Generate a fresh Fernet key:

```powershell
platform-proto\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Path discovery for labelme platform packaging:

- By default labelme walks up parent directories looking for `platform-proto/shared/packaging.py`.
- If you move folders apart, set:
  ```powershell
  $env:PLATFORM_PROTO_ROOT = "C:\path\to\platform-proto"
  ```
  in the environment where labelme runs.

### 5. Storage: Local Stand-in vs MinIO/Docker

**Automatic behavior (`start.bat` / `start.ps1`):**

1. If the `docker` command exists, runs `docker compose up -d` from `platform-proto/`.
2. If compose succeeds, uses MinIO at `127.0.0.1:9000` and runs `init_buckets.py`.
3. Otherwise starts `scripts/local_s3.py` hidden in background, waits for port 9000, runs `init_buckets.py`.

**`docker-compose.yml` services:**

- `minio/minio:latest` on ports `9000` (S3 API) and `9001` (console), data volume `minio-data`.
- `minio/mc` one-shot container creating `source-videos`, `annotations`, `qa-reviewed`.

> On the original test machine, Docker was unavailable and MinIO binaries/images were not available offline, so all verification used `scripts/local_s3.py` and moto. The compose file is provided for Docker-capable machines.

**Manual bucket creation:**

```powershell
cd platform-proto
.\.venv\Scripts\python.exe scripts\init_buckets.py
.\.venv\Scripts\python.exe scripts\seed_videos.py   # optional 6 sample MP4s + seed/links.txt
```

`seed_videos.py` renders six tiny MP4s with OpenCV, uploads to `source-videos` under `seed/seed_001.mp4` … `seed/seed_006.mp4`, and writes `seed/links.txt`.

---

## Running LabelmeUp

### Start the Platform

```powershell
cd platform-proto
.\start.bat
```

This starts storage + backend and opens `http://127.0.0.1:8000/login`. To run without opening a browser:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start.ps1 -NoBrowser
```

Linux/macOS (if supported in your environment):

```bash
cd platform-proto
./start.sh
./stop.sh
./reset.sh
```

Check logs if startup fails:

- `platform-proto/.run/local_s3.log`, `.run/local_s3.err.log`
- `platform-proto/.run/backend.log`, `.run/backend.err.log`

### Stop / Reset / Seed

```powershell
cd platform-proto
.\stop.bat      # stop backend + local storage
.\reset.bat     # DESTRUCTIVE: stop, wipe data/ and .local-s3/, restart clean, seed sample videos
.\start.bat     # start again without wiping state
.\.venv\Scripts\python.exe scripts\seed_videos.py
```

`reset.bat` clears the SQLite DB and local objects, restarts, creates buckets, and seeds sample data. Back up `platform-proto/data/` and `.local-s3/` if you need to preserve work.

### Demo Logins

| Role | Email | Password | Notes |
|------|-------|----------|-------|
| Admin | `admin@koi.com` | `admin123` | Auto-created on first startup on empty DB (change via `.env` before first start). |
| Lead | `lead@koi.com` | `lead123` | Create once in `/admin` → Users with role `lead`. |
| Annotator | `ann@koi.com` | `ann123` | Create once in `/admin` → Users with role `annotator`. |

### Start labelme-batch

```powershell
cd labelme-batch
.\.venv\Scripts\python.exe -m labelme
# or
.\run.bat
```

Verify version and headless smoke if needed:

```powershell
.\.venv\Scripts\python.exe -m labelme --version
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe tests\smoke_platform.py
```

Menu bar should show **Batch** and **Platform**.

### Register the `labelme-platform://` Launcher

Browser pages `/annotator` and `/lead` have **Open in labelme** buttons that hand a one-time token to labelme via a custom URL protocol. Register the handler once per Windows user (no admin rights required):

```powershell
cd labelme-batch

# 1. Preview the exact registry command without touching the registry
.\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run

# 2. Register HKCU\Software\Classes\labelme-platform
.\.venv\Scripts\python.exe -m labelme.platform.launcher register

# 3. Optional: inspect / remove
.\.venv\Scripts\python.exe -m labelme.platform.launcher show --dry-run
.\.venv\Scripts\python.exe -m labelme.platform.launcher unregister
```

What registration writes:

- Key: `HKCU\Software\Classes\labelme-platform`
- Default value: `URL:Labelme Platform Launch`
- `URL Protocol` value: empty
- `shell\open\command` default:
  ```text
  "<labelme-batch pythonw.exe>" -m labelme --platform-launch "%1"
  ```

Options:

- `--python C:\custom\python.exe` overrides the Python executable path used in the command.
- The app never modifies the registry automatically.
- The registered command launches labelme with `--platform-launch <url>`; startup validates/consumes the token and (for `annotate`) loads assignments.
- **Note:** Automated verification used a fake `winreg` module and dry-run output; the actual registry was not modified during verification.

**Browser CORS note:** If you open the dashboard from an origin other than `http://127.0.0.1:8000` or `http://localhost:8000`, set `LOCAL_S3_CORS_ORIGINS` to that origin in `platform-proto/.env` and restart storage. Real S3/Wasabi buckets also need equivalent CORS rules for browser PUT uploads.

---

## Usage Guide — A to Z

This walkthrough covers the full workflow from empty database to QA output. See `platform-proto/docs/MANUAL_TEST.md` for a checkbox-style manual acceptance script and `platform-proto/docs/VERIFY.md` for automated coverage.

### Step 1 — Admin Setup

1. Open `http://127.0.0.1:8000/login` and sign in as `admin@koi.com` / `admin123`.
2. `/admin` → **Users**: create a lead (`lead@koi.com` / `lead123`) and an annotator (`ann@koi.com` / `ann123`).
3. **Projects**:
   - create an **annotation** project (e.g. `Road Signs`), assign a lead if desired, set ordered labels such as:
     ```text
     car,#e6194b
     person,#3cb44b
     sign,#4363d8
     ```
   - optionally create a **classification** project with ordered flags (e.g. `clear`, `blurry`, `night`). Trying to set labels on a classification project returns 400 and vice versa.
4. **Legacy video links:** upload `platform-proto/seed/links.txt` (or your `.txt` file) via **Upload links**; duplicate URLs are skipped by URL hash.
5. **Data intake:** use the unified intake section to paste links, upload an image/zip via presigned URL, or add a raw S3 source and scan it.
6. **Stats:** `/admin` shows project-level status counts.

### Step 2 — Storage Configs

1. Open `/storage` as admin or lead.
2. Create a config:
   - `global` scope (one default) or `project` scope (bind to a project);
   - endpoint/public endpoint (default `http://127.0.0.1:9000`), annotation bucket, raw bucket, QA bucket, access key, secret key, region.
3. Save; the secret is encrypted at rest and never returned again (only `has_secret` / `secret_key_set`).
4. Use **Test** to check S3 access.
5. Set global default and/or project default. Clearing a project default falls back to global.
6. Annotator accounts attempting `/storage` or `/api/storage-configs` receive 403.

### Step 3 — Data Intake & Assignment

1. As admin on `/admin`, upload a dataset/image into a project or add a raw-source bucket/prefix; inspect the unified data list.
2. As lead on `/lead`, view **Data items**, assign an unassigned item to an annotator. Duplicate assignment returns 409; hidden project/data returns 404.
3. As annotator on `/annotator`, the data item appears in the own-items table; **Download** requests a presigned URL from the effective raw bucket and flips status `assigned -> downloaded`.
4. Annotators can report frame progress (`GET/POST /api/annotator/progress`) or use the dashboard form.

### Step 4 — Upload Checks

1. As lead on `/lead`, create a **check template**:
   - prefix format e.g. `manual/{annotator}/{date}/` or `projects/{annotator}/{date}/`;
   - choose the storage config whose bucket should be listed;
   - exactly one `{annotator}` and one `{date}` are required.
2. Ensure objects exist under matching prefixes (for project matching, include `project_<id>/` in the key, e.g. `manual/ann/2026-12-21/project_1/file.jpg`).
3. Select annotators, date and optional project subset, run **Upload check**.
4. Result groups objects found/matched per annotator/project, plus unmatched objects and per-annotator errors. The backend uses S3 ListObjectsV2 only — no shell commands, downloads, or client credentials.

### Step 5 — Annotator Workflow

As annotator on `/annotator`:

- summary cards and per-project table;
- rejected revision callout with lead review comments;
- per-video version history;
- assigned data items with **Download**;
- progress report form/table;
- **Dataset upload** form:
  - folder of images + labelme JSONs, or canonical `.zip`;
  - project/date/dataset name and optional frame counts;
  - browser packages and splits into parts, shows progress, and records batch history;
- legacy **Download video** / **Start annotation** buttons for assigned videos.

### Step 6 — Legacy Video Annotation in labelme

1. Start labelme-batch.
2. `Platform > Login...`: server `http://127.0.0.1:8000`, annotator email/password.
3. `Platform > Refresh My Assignments`: shows assigned videos and statuses.
4. `Platform > Download Selected Video...`: downloads source MP4 via presigned GET.
5. `Platform > Extract Frames...`: extracts every Nth frame (default 10) with OpenCV into `%USERPROFILE%\.labelme_platform\work\assignment_<id>\` and opens the folder.
6. `Platform > Load Project Labels`: loads project label list into labelme.
7. Draw/save annotations in labelme.
8. `Platform > Submit Annotations...`: zips JSONs + manifest, presigned PUT to `annotations/p<pid>/v<vid>/a<aid>/v<version>.zip`, registers submission with idempotency key.
9. If lead rejects, annotator dashboard and `Refresh My Assignments` show reason; fix annotations and resubmit → version + 1. Approved submissions are final.

### Step 7 — Dataset Package Upload from labelme

1. Have a folder of annotated frames (images + labelme `.json` files).
2. `Platform > Upload Dataset Package...`.
3. Choose project, date (`YYYY-MM-DD`), dataset name; confirm.
4. labelme:
   - packages the work folder into canonical `labelme-dataset-v1` bytes;
   - fetches `/api/annotator/upload-batches/limits`;
   - creates/resumes batch;
   - for each part requests presigned PUT, uploads bytes, registers key/size/SHA-256/idempotency key;
   - completes merge and submits;
   - on unreachable server queues `<queue>/datasets/<key>.json` + `.zip`.
5. Re-uploading same `(project, date, dataset_name)`:
   - resumes latest `partial`/`complete`;
   - treats `submitted`/`approved` as already done;
   - creates next version after `rejected` and shows reason.
6. Lost responses at create/upload/register/complete/submit are safe to retry with stable part idempotency keys.

### Step 8 — Dataset Package Upload from Browser

1. On `/annotator`, use the dataset upload card.
2. Choose a folder (or a pre-built canonical `.zip`), project, date, dataset name and optional frame counts.
3. Browser code:
   - for a folder: builds canonical deterministic STORE zip (`Platform.packageDatasetFiles`) with rewritten annotation `imagePath`, SHA-256 via WebCrypto (`sha256Hex`);
   - for a zip: uploads canonical bytes;
   - splits by limits endpoint (`max_part_bytes`), requests presigned PUT per part, uploads directly to storage, registers parts, completes and submits;
   - on 409 create conflict resumes matching partial/complete batch and skips already registered parts.
4. Browser uploads require local S3 CORS (default origins) or real-bucket CORS.

### Step 9 — Lead Review, Rejection & Versioning

On `/lead`:

- **Legacy submissions:**
  - filter by annotator, project, status, submitted-date range;
  - select rows → bulk offline-review zip (`manifest.json` + each raw submission zip);
  - **Approve** / **Reject** (reject requires reason; double review 409);
  - approved state final.
- **Dataset upload batches:**
  - filter by annotator/project/status/date;
  - inspect frames, parts, manifest, client manifest, reviews, rejection reason;
  - select batches → bulk side-by-side deterministic review zip (`labelme-review-merged-v1`);
  - download single package via presigned GET;
  - **Approve** / **Reject** with reason.
- Hidden/foreign resources return 404.

### Step 10 — Push Approved Data to QA

On `/lead` → **Push approved data to QA**:

1. Choose annotator and optional date range.
2. Job copies:
   - every approved legacy submission in range; and
   - every approved upload batch in range,
   into each item's effective QA bucket.
3. Jobs table shows status, attempts, copied/failed counts, error; **Details** shows per-item source/destination buckets/keys/status.
4. Failed/pending jobs can be retried; only non-copied items run; attempts increment.
5. Downstream QA can read objects directly from the QA bucket/prefix.

### Step 11 — Dashboard ↔ labelme Launch Handoff

- **Browser → labelme:**
  - click **Open in labelme** on `/annotator` (action `annotate`) or `/lead` (action `review`);
  - browser requests one-time token and navigates to `labelme-platform://launch?server=...&token=...&action=...`;
  - Windows opens registered launcher → labelme `--platform-launch` consumes token → user/session loaded; annotate loads assignments.
  - Requires prior `labelme.platform.launcher register` (or browser prompt/manual handling).
- **labelme → browser:**
  - `Platform > Open Dashboard` requests dashboard token and opens `/launch/<token>`;
  - page validates/consumes token once, writes session to browser `localStorage`, redirects by role.
- Tokens expire (default 300 s), are single-use, and cannot be replayed.

### Step 12 — Offline Queue & Retry

Default queue root: `%USERPROFILE%\.labelme_platform\queue\` (or Linux/macOS equivalent).

- **Legacy submissions:** zip + JSON record with stable `idempotency_key`.
- **Dataset packages:** `datasets/<queue_key>.json` + `datasets/<queue_key>.zip`.
- Triggered when labelme gets a network error during legacy submission or dataset upload.
- Retry occurs:
  - automatically on next successful Login / Open Dashboard;
  - manually via `Platform > Retry Offline Queue`.
- Retry summary keeps keys `retried`, `succeeded`, `failed`, `errors`, `succeeded_keys` and combines both queues.
- Items remain queued on failure and are removed only on success/already-submitted/already-approved.
- `Platform > Queue Status` lists both legacy and dataset queue entries.

---

## labelme Batch Menu — Complete Feature Reference

The Batch menu reimplements the convenience features from the standalone reference script natively in labelme, with crash-safety and file-integrity improvements.

### Matching semantics

- Rectangles are matched using bbox IoU (`MIN_MATCH_IOU = 0.40`) plus per-edge padding tolerance.
- Default match padding: **10 px** (settable 0–100 via **Set Match Padding (px)...**).
- Matching requires same label unless an action explicitly changes labels.
- Targets are frames in labelme's current file list; missing target JSON files are skipped and reported; corrupt JSON is skipped/reported instead of crashing.

### Safety behavior for write actions

- Dry-run preview with counts for destructive actions.
- Explicit confirmation dialog.
- Timestamped backup in `<folder>/.labelme_batch_backup/` before modifying JSON.
- Atomic write (temp + `os.replace`) and JSON reload validation.
- Cancellable progress dialog for long operations.
- All actions guarded: exceptions show a `QMessageBox` and log; they never escape to the Qt event loop.

### Quality reports

- **Evaluate Current Frame Quality** compares the current frame against the previous frame and categorizes motion.
- **Generate Dataset Quality Report...** classifies frame-to-frame motion across all opened frames and reports duplicate/motion summary and verdict.
- Thresholds can be adjusted via the thresholds dialog when prompted.

### Dataset organization

- **Separate Files...** moves images to `Images/` and label JSONs to `Jsons/` after dry-run/confirm.
- **Combine Files...** moves them back to their parent folder after dry-run/confirm.
- Both update labelme's file list and preserve backups.

---

## labelme Platform Menu — Complete Feature Reference

| Action | Network | Writes Local Files | Notes |
|--------|---------|--------------------|-------|
| Login... | Yes | No | JWT only in memory; never stored on disk. |
| Open Dashboard | Yes | No | Opens browser with one-time launch token. |
| Logout | No | No | Clears session/work selection. |
| Refresh My Assignments | Yes | No | Loads legacy video assignments. |
| Download Selected Video... | Yes | Yes `~/.labelme_platform/videos/` | Presigned GET; marks downloaded. |
| Extract Frames... | No | Yes `~/.labelme_platform/work/assignment_<id>/` | OpenCV frame extraction. |
| Load Project Labels | Yes | No | Updates labelme label widgets/config. |
| Submit Annotations... | Yes | Yes zip/queue | Presigned PUT + idempotent register; queues offline on network error. |
| Upload Dataset Package... | Yes | Yes queue on failure | Canonical package, split upload, merge, submit; annotator role only. |
| Retry Offline Queue | Yes | Yes queue updates | Retries both legacy and dataset queues. |
| Queue Status | No | No | Lists legacy + dataset queued records. |

Additional details:

- `PlatformController` has a headless mode used by tests/e2e; GUI mode uses dialogs/prompts.
- `Upload Dataset Package...` accepts `auto_upload` config (`project_id`, `date`, `dataset_name`, `work_dir`, optional counts) for headless tests.
- All menu actions are wrapped with guarded error handling.

---

## API Reference Summary

Base URL: `http://127.0.0.1:8000`  
Auth: `Authorization: Bearer <JWT>` (except public endpoints).  
Detailed request/response schemas, status codes and examples: [`platform-proto/docs/API.md`](platform-proto/docs/API.md).

### Health, auth and pages

| Method | Path | Role | Purpose |
|--------|------|------|---------|
| GET | `/api/health` | public | `{status, version}` |
| POST | `/api/auth/login` | public | Email/password → JWT + user |
| GET | `/api/auth/me` | any | Current user |
| POST | `/api/auth/change-password` | any | Change own password |
| GET | `/`, `/login`, `/admin`, `/lead`, `/annotator`, `/storage` | public page | Static HTML dashboards |
| GET | `/launch/{token}` | public page | One-time dashboard launch (dashboard tokens only) |

### Admin — users, projects, labels, flags, stats, legacy import, audit

| Method | Path | Purpose |
|--------|------|---------|
| GET/POST | `/api/admin/users` | List/create users |
| PATCH/DELETE | `/api/admin/users/{user_id}` | Update/soft-delete user |
| GET/POST | `/api/admin/projects` | List/create projects (`type`: annotation/classification) |
| GET/PATCH/DELETE | `/api/admin/projects/{project_id}` | Get/rename/delete project (delete only if no videos) |
| PUT | `/api/admin/projects/{project_id}/labels` | Replace ordered labels (annotation projects only) |
| PUT | `/api/admin/projects/{project_id}/flags` | Replace ordered flags (classification projects only) |
| GET | `/api/admin/stats` | Admin project/status stats |
| GET | `/api/admin/projects/{project_id}/videos` | Legacy videos in project |
| POST | `/api/admin/projects/{project_id}/import-links` | Multipart `.txt` link import with dedupe/validation |
| GET | `/api/admin/audit?limit=200` | Recent audit rows |

### Admin — unified data intake

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/admin/projects/{project_id}/data-items/links` | Paste/add links as data items |
| POST | `/api/admin/projects/{project_id}/data-items/upload-url` | Presigned upload URL for image/zip |
| POST | `/api/admin/projects/{project_id}/data-items/register-upload` | Register uploaded object, size, SHA-256, zip metadata |
| GET | `/api/admin/data-items` | Filter unified data items |
| GET | `/api/admin/raw-sources` | List raw-source bucket/prefix entries |
| POST | `/api/admin/projects/{project_id}/raw-sources` | Create raw source |
| PATCH/DELETE | `/api/admin/raw-sources/{source_id}` | Update/delete raw source |
| POST | `/api/admin/raw-sources/{source_id}/scan` | S3 list scan + import/dedupe |

### Storage configs (admin + lead)

| Method | Path | Purpose |
|--------|------|---------|
| GET/POST | `/api/storage-configs` | List/create encrypted storage configs |
| PATCH | `/api/storage-configs/{config_id}` | Edit config (secret-preserving if omitted) |
| POST | `/api/storage-configs/{config_id}/test` | Test S3 access |
| POST | `/api/storage-configs/{config_id}/set-default` | Set global/project default |
| PUT | `/api/projects/{project_id}/default-storage` | Set/clear project default and return effective config |

### Common authenticated

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/projects` | Visible projects + labels/flags |
| GET | `/api/projects/{project_id}/labels` | Project labels/flags/type for labelme |

### Launch tokens

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/api/launch/tokens` | Mint one-time dashboard/protocol token |
| POST | `/api/launch/consume` | Exchange protocol token atomically for JWT |
| GET | `/launch/{token}` | Browser dashboard one-time launch page |

### Lead — legacy videos, submissions, QA

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/lead/annotators` | Visible annotators |
| GET | `/api/lead/videos` | Videos + assignment state |
| POST | `/api/lead/assignments` | Atomic video assignment |
| GET | `/api/lead/submissions` | Filtered legacy submissions |
| POST | `/api/lead/submissions/{submission_id}/review` | Approve/reject submission |
| POST | `/api/lead/submissions/download` | Bulk offline-review zip (1–200 ids) |
| GET | `/api/lead/qa/jobs` | List QA jobs |
| GET | `/api/lead/qa/jobs/{job_id}` | QA job detail |
| POST | `/api/lead/qa/jobs` | Create + execute QA push |
| POST | `/api/lead/qa/jobs/{job_id}/retry` | Retry failed/pending items |

### Lead — stats, data assignment, check templates, upload check

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/lead/stats` | Scoped stats |
| GET | `/api/lead/data-items` | Visible data items |
| POST | `/api/lead/data-assignments` | Atomically assign data item |
| GET/POST | `/api/lead/check-templates` | List/create templates |
| PATCH/DELETE | `/api/lead/check-templates/{template_id}` | Update/delete template |
| POST | `/api/lead/upload-check` | List-only prefix upload check |

### Lead — dataset upload batch review

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/lead/upload-batches` | Filter visible batches |
| GET | `/api/lead/upload-batches/{batch_id}` | Batch detail |
| POST | `/api/lead/upload-batches/{batch_id}/review` | Approve/reject submitted batch |
| POST | `/api/lead/upload-batches/{batch_id}/download-url` | Presigned single package download |
| POST | `/api/lead/upload-batches/download` | Bulk side-by-side review zip |

### Annotator — legacy workflow, summary, data, progress

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/annotator/videos` | Own video assignments + submissions/reviews |
| GET | `/api/annotator/summary` | Own counts/projects/rejections/progress |
| GET | `/api/annotator/data-items` | Own assigned data items |
| POST | `/api/annotator/data-items/{item_id}/download-url` | Presigned data download |
| GET/POST | `/api/annotator/progress` | List/upsert progress reports |
| POST | `/api/annotator/assignments/{assignment_id}/download-url` | Presigned video download |
| POST | `/api/annotator/assignments/{assignment_id}/in-progress` | Mark video in progress |
| POST | `/api/annotator/assignments/{assignment_id}/submission-url` | Presigned submission zip PUT |
| POST | `/api/annotator/assignments/{assignment_id}/submit` | Idempotent submission register |

### Annotator — dataset upload batches

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/annotator/upload-batches/limits` | Part limits |
| GET/POST | `/api/annotator/upload-batches` | List/create batch |
| GET | `/api/annotator/upload-batches/{batch_id}` | Batch detail |
| POST | `/api/annotator/upload-batches/{batch_id}/parts/url` | Presigned PUT for part |
| POST | `/api/annotator/upload-batches/{batch_id}/parts/register` | Verify/register uploaded part |
| POST | `/api/annotator/upload-batches/{batch_id}/complete` | Merge parts + validate package |
| POST | `/api/annotator/upload-batches/{batch_id}/submit` | Submit complete batch |

---

## Canonical Package & Review Archive Formats

### Dataset package — `labelme-dataset-v1`

```text
manifest.json
<dataset_slug>/
  frame_000001.jpg
  frame_000001.json
  nested/
    frame_000002.png
    frame_000002.json
```

Example root manifest shape:

```json
{
  "format": "labelme-dataset-v1",
  "dataset_name": "Road Dataset",
  "dataset_slug": "Road_Dataset",
  "folder": "Road_Dataset",
  "image_count": 2,
  "annotation_count": 2,
  "file_count": 4,
  "metadata": {"source": "labelme"},
  "files": [
    {
      "path": "frame_000001.jpg",
      "archive_path": "Road_Dataset/frame_000001.jpg",
      "kind": "image",
      "size": 12345,
      "sha256": "..."
    }
  ]
}
```

Determinism notes:

- `dataset_name` sanitized to safe slug; duplicate/unsafe paths rejected.
- JSON annotation `imagePath` rewritten relative to JSON location.
- Fixed zip date `(2020,1,1,0,0,0)` and sorted archive entries allow byte-for-byte reproducible packages for unchanged datasets/metadata.
- Browser and labelme both use the same packaging rules.

### Server-side merge metadata

Stored on batch/manifest after `complete`:

- package summary / counts / slug / SHA-256;
- uploaded part checksums, sizes, frame counts;
- client-provided manifest and optional manifest diff;
- final `object_key`/`final_object_key`;
- review history and rejection reason.

### Review merged archive — `labelme-review-merged-v1`

```text
manifest.json
annotator_<aid>_batch_<bid>_v<version>/
  manifest.json
  <dataset_slug>/
    ...
annotator_<aid>_batch_<bid2>_v<version>/
  manifest.json
  <dataset_slug>/
    ...
```

Root `manifest.json`:

```json
{
  "format": "labelme-review-merged-v1",
  "metadata": {},
  "folders": [
    {
      "folder": "annotator_4_batch_1_v2",
      "dataset_name": "Live Road Set",
      "dataset_slug": "Live_Road_Set",
      "file_count": 4,
      "image_count": 2,
      "annotation_count": 2
    }
  ],
  "files": ["annotator_4_batch_1_v2/manifest.json", "..."]
}
```

Duplicate folder labels receive numeric suffixes (`_2`, `_3`, ...) deterministically.

---

## Testing & Verification

Run from the appropriate directory. Tests use isolated temporary SQLite/moto S3 or isolated live ports/temp storage and do not touch dev data.

### Platform `platform-proto`

```powershell
cd platform-proto

# Unit/API tests: auth, roles, workflow, races, intake, storage configs,
# checks, annotator dashboard, launch tokens, packaging/batches/review/QA
.\.venv\Scripts\python.exe -m pytest tests -q
# Expected: 52 passed (one Starlette/httpx deprecation warning)

# Extended isolated live end-to-end:
# - own uvicorn + local_s3 on free ports, temp SQLite + temp S3
# - v0.1 legacy flow with real labelme controller
# - Iteration 2 storage configs, intake, upload check, canonical 4-part split,
#   merge, review v1 rejected/v2 approved, bulk review zip, offline queue retry,
#   QA push with mixed per-project buckets, audit/DB assertions
.\.venv\Scripts\python.exe e2e\e2e_test.py
# Expected: exit 0, final line E2E PASS ... Iteration 2 ...
```

### Desktop `labelme-batch`

```powershell
cd labelme-batch
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"

# Full suite: upstream labelme + Batch menu + Platform integration
.\.venv\Scripts\python.exe -m pytest tests -q
# Expected: 163 passed

# Offscreen real MainWindow smoke:
# Batch + Platform menus, 11 Platform actions, dialogs, labels,
# deterministic canonical packaging + offline batch queue status
.\.venv\Scripts\python.exe tests\smoke_platform.py
# Expected: SMOKE_PLATFORM PASS (11 actions, 5 checks)
```

### Useful targeted commands

```powershell
# Platform batch/package tests
cd platform-proto
.\.venv\Scripts\python.exe -m pytest tests\test_upload_batches.py -q

# Labelme batch upload + platform integration tests
cd ..\labelme-batch
.\.venv\Scripts\python.exe -m pytest tests\platform_integration\test_batch_upload.py tests\platform_integration\test_platform.py -q
```

### Verification summary (v0.2-proto)

- Platform tests: **52 passed**.
- Extended isolated e2e: **E2E PASS** — v0.1 legacy story + Iteration 2 story; labelme live canonical package split into **4 parts** and merged; live offline queue on refused endpoint then login auto-retry; QA mixed storage-config buckets 3/3 copied.
- labelme tests: **163 passed**.
- Offscreen smoke: **SMOKE_PLATFORM PASS** (11 actions, 5 checks).
- Node `--check` and browser packaging harness passed for dashboard JS (from I2-5 verification).
- Full historical results and coverage details: `platform-proto/docs/VERIFY.md`, `labelme-batch/docs/VERIFY.md`.

---

## Local Mode Deep Dive — Files, Startup & Backup

This section expands the earlier summary for operators:

### Data stored locally

| Item | Location | Notes |
|------|----------|-------|
| SQLite DB | `platform-proto/data/platform.db` | Users, projects, submissions, configs, jobs, audit |
| Local objects | `platform-proto/.local-s3/<bucket>/...` | Used when local S3 stand-in runs |
| Runtime logs/PIDs | `platform-proto/.run/` | Backend/local S3 logs and pid files |
| Config | `platform-proto/.env` | Created from `.env.example` on first start |
| Labelme videos | `%USERPROFILE%\.labelme_platform\videos\` | Downloaded source videos |
| Labelme work | `%USERPROFILE%\.labelme_platform\work\assignment_<id>\` | Extracted frames + JSONs |
| Labelme queue | `%USERPROFILE%\.labelme_platform\queue\` | Legacy zips/records + `datasets/` records/zips |
| Labelme batch backups | `<annotation folder>/.labelme_batch_backup/` | Timestamped JSON backups |

### Startup sequence (`start.bat` → `scripts/start.ps1`)

1. Checks `.venv` exists; errors with install hint if missing.
2. Copies `.env.example` → `.env` if missing.
3. Creates `.run/` and `data/`.
4. If `docker compose up -d` succeeds, uses MinIO; else starts `local_s3.py` hidden.
5. Waits for bucket init (`init_buckets.py`) to create buckets.
6. Starts uvicorn (`backend.app.main:app`) on `127.0.0.1:8000` hidden with logs in `.run/`.
7. Opens login URL unless `-NoBrowser`.

### Why it works without cloud

- Storage access uses boto3 with path-style endpoint override; the same API calls work against local_s3, MinIO, S3 and Wasabi by changing endpoint/credentials.
- Presigned URLs are generated by boto3/botocore against the configured endpoint; local_s3 accepts path-style presigned requests.
- Browser dashboards and labelme never need cloud SDK credentials.
- `moto[server]` is only for unit tests; runtime local storage is `scripts/local_s3.py`.

### Backing up / moving local data

- Stop platform (`.\stop.bat`).
- Copy `platform-proto/data/` and `platform-proto/.local-s3/` (or MinIO volume) together for a consistent snapshot.
- Keep `.env` secret/encryption key (`FERNET_KEY`) with encrypted storage configs; without the same key, stored storage-config secrets cannot be decrypted.

---

## Production Deployment Guide

`v0.2-proto` is intentionally local/demo-grade. This section describes how to take the same architecture to production without rewriting the workflow.

> **Do not expose the prototype directly to the internet.** Complete the hardening items below first.

### Target Production Architecture

```mermaid
flowchart LR
    U["Users / Browsers<br/>HTTPS"] --> RP["Reverse proxy / ingress<br/>TLS, security headers, rate limits"]
    RP --> API1["FastAPI backend replicas<br/>stateless"]
    API1 --> PG[("PostgreSQL<br/>managed, backups/PITR")]
    API1 --> REDIS[("Redis / broker")]
    REDIS --> W["Worker pool<br/>QA copy, merge, scans"]
    API1 --> S3[("S3 / Wasabi / MinIO<br/>TLS, bucket policies, CORS")]
    W --> S3
    API1 --> SM["Secrets manager / KMS"]
    API1 --> OBS["Logs, metrics, traces, alerts"]
    W --> OBS
    B["labelme-batch clients"] --> RP
```

### 1. Database

- Move `DATABASE_URL` to PostgreSQL (e.g. `postgresql+psycopg://...`).
- Add Alembic/Flask-style migrations; replace startup lightweight SQLite migration with versioned migrations.
- Run database backups/PITR; test restore.
- Keep transactional/unique constraints:
  - atomic assignment conditional updates;
  - unique video URL hash;
  - unique submission idempotency keys;
  - unique upload batch part/idempotency constraints;
  - single-use launch token consumption.
- Because prototype jobs and batch merge rely on in-process behavior, add row locking (`SELECT ... FOR UPDATE`/advisory locks) when moving to multiple workers.

### 2. Object Storage & CORS

- Create separate buckets/prefixes for raw, annotation and QA data (per environment/project as needed).
- Use TLS endpoints (`https://...`) and a public endpoint reachable by browsers/labelme for presigned URLs.
- Enable server-side encryption, versioning/lifecycle/retention policies, access logging and least-privilege IAM users/roles.
- Remove local_s3 from production entirely.
- Configure bucket CORS for the dashboard origin so browser dataset uploads can PUT parts:

Example S3/MinIO CORS rule:

```json
[
  {
    "AllowedOrigins": ["https://annotate.example.com"],
    "AllowedMethods": ["GET", "HEAD", "PUT"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

- Ensure presigned URLs use the public endpoint (`S3_PUBLIC_ENDPOINT`) while server-side operations use internal endpoint if desired.
- Configure project/global storage configs through `/storage`; test each with `/test` before use.
- Plan part cleanup/TTL if uploads are abandoned; production should consider native S3 multipart uploads or streaming merge with bounded memory.

### 3. Secrets & Encryption

- Generate a unique Fernet key (`FERNET_KEY`) per environment and store it in KMS/Vault/secret manager—not `.env` in git.
- Plan key rotation/re-encryption for stored storage-config secrets.
- Use strong unique `JWT_SECRET`, `ADMIN_PASSWORD`, storage credentials; never use defaults.
- Rotate storage access keys; grant least privilege (List/Get/Put/Copy/Delete scoped to needed buckets/prefixes).
- Remove `.env`, local DB, `.local-s3` and runtime logs from any shared artifact.

### 4. Authentication, HTTPS & Browser Security

- Terminate TLS at a reverse proxy/ingress; redirect HTTP → HTTPS.
- Replace `localStorage` JWT with short-lived access token + rotating refresh token in secure `HttpOnly`, `SameSite` cookies, or a hardened session strategy.
- Add logout/token revocation, password policy, account lockout/rate limiting, MFA/SSO if needed.
- Add security headers (CSP, HSTS, X-Content-Type-Options, Referrer-Policy), CSRF protections where cookie auth is used, and strict CORS allowlist.
- `JWT_EXPIRES_MINUTES` should be short in production; token refresh flow is a new feature to add.
- Restrict `/api/*` and dashboards behind HTTPS and consider SSO/identity proxy.
- Ensure only backend server talks to database/secret manager/local filesystem.

### 5. Background Jobs & Large Files

- Move QA copy jobs to a durable worker queue (Celery/RQ/Arq + Redis/SQS) with retries, backoff, dead-letter handling, idempotency and progress.
- Move upload-batch merge/validation and dataset S3 scans to background workers so API requests stay fast.
- Enforce package limits, bounded memory/streaming, virus/content scanning and archive-bomb defense.
- Consider native S3 multipart uploads or chunked streaming merge with cleanup.
- Large raw-source auto-scans should be scheduled/queued with pagination and rate limits.

### 6. Application Serving & Scaling

- Run uvicorn/gunicorn behind reverse proxy with worker processes only after moving off SQLite and in-process job assumptions.
- Add health/readiness probes (`/api/health` exists), graceful shutdown, structured logs and request IDs.
- Serve static pages via backend or a CDN/reverse proxy; keep CSP compatibility with plain JS.
- Scale API replicas horizontally with shared PostgreSQL, Redis and object storage.
- Add environment-specific config (dev/staging/prod) and container images/infrastructure as code.

### 7. Observability, Backups & Compliance

- Centralized logging/metrics/tracing (OpenTelemetry, Prometheus, Grafana/Sentry or similar).
- Alert on failed QA jobs, storage test failures, upload batch failures, 5xx rates and auth anomalies.
- Automated DB + object storage backup and restore tests; retention/legal deletion policy.
- Audit log shipping/retention; protect PII and dataset access per company policy.
- Penetration test and security review before real annotation data.

### 8. Desktop Client Distribution

- Build/install labelme-batch in a controlled Python environment; pin `onnxruntime==1.19.2` on affected Windows setups.
- Distribute the repo/package internally or create a signed installer; keep GPL-3.0 compliance for labelme-derived code.
- Register `labelme-platform://` per user via `labelme.platform.launcher register` or deploy via login script; keep `--python` explicit if multiple Pythons exist.
- Use `PLATFORM_PROTO_ROOT` if packaging module location differs after installation.
- Configure HTTPS server URL; consider certificate trust and proxy environments.
- Update/rotate release artifacts; keep labelme user data/queue paths in user profile.

### 9. Production Readiness Checklist

- [ ] PostgreSQL + migrations + backups/PITR verified.
- [ ] Real S3/Wasabi/MinIO with TLS, IAM least privilege, encryption, versioning/lifecycle and CORS tested.
- [ ] Unique production `FERNET_KEY`, `JWT_SECRET`, admin password stored in secret manager; rotation plan.
- [ ] HTTPS reverse proxy, secure cookies/auth, rate limits, security headers, CORS allowlist.
- [ ] Background worker for QA copy/merge/scan with retries/idempotency.
- [ ] Large dataset/package load test and memory/part cleanup plan.
- [ ] Malware/content scanning and stricter annotation validation.
- [ ] Logging/metrics/alerting/backups/monitoring and incident runbooks.
- [ ] Real-browser Playwright/Cypress e2e + real-display labelme smoke + real storage integration in CI.
- [ ] Windows launcher installation/upgrades tested on target machines.
- [ ] GPL-3.0 source/notice compliance and internal legal/security approval.

### Example production-oriented env skeleton

```dotenv
APP_HOST=0.0.0.0
APP_PORT=8000
DATABASE_URL=postgresql+psycopg://labelme:${DB_PASSWORD}@db.internal:5432/labelme
JWT_SECRET=<from-secret-manager>
JWT_EXPIRES_MINUTES=30
FERNET_KEY=<unique-key-from-secret-manager>
LAUNCH_TOKEN_EXPIRES_SECONDS=300
AUTO_SCAN_INTERVAL_SECONDS=300
UPLOAD_PART_MAX_BYTES=8388608

ADMIN_EMAIL=admin@yourdomain.example
ADMIN_PASSWORD=<strong-initial-password>

S3_ENDPOINT=https://s3.internal.example
S3_PUBLIC_ENDPOINT=https://s3.public.example
S3_KEY=<least-privilege-access-key>
S3_SECRET=<secret-from-secret-manager>
S3_REGION=us-east-1
SOURCE_BUCKET=labelme-raw
ANNOTATION_BUCKET=labelme-annotations
QA_BUCKET=labelme-qa
PRESIGN_EXPIRES=900
```

> The prototype does not use `APP_HOST`/`APP_PORT` in the start script (it hardcodes 127.0.0.1:8000); production should run uvicorn/gunicorn with proper bind settings and reverse proxy.

---

## Quick Answers (FAQ)

### What is LabelmeUp in one sentence?

LabelmeUp is an offline-first image and video annotation platform that wraps the **labelme** desktop editor with a local FastAPI server for roles, assignments, canonical dataset packages, human review, versioned rework and tracked QA handoff.

### Is LabelmeUp free and open source?

Yes. The combined repository is distributed under **GPL-3.0** because it includes labelme-derived code. See [`LICENSE`](LICENSE) and [`labelme-batch/LICENSE`](labelme-batch/LICENSE); keep upstream labelme notices when redistributing modified versions.

### Does LabelmeUp work completely offline?

Yes. At runtime, dashboards are static files served by the local FastAPI backend, application state lives in SQLite, objects are stored by the bundled `scripts/local_s3.py` stand-in, and the labelme client can queue submissions and dataset packages when the server is unavailable. Python packages need to be installed once; no cloud, CDN or internet access is needed to use the app.

### Do I need Docker, AWS or Wasabi to run LabelmeUp?

No. Without Docker, `start.bat` automatically runs the local S3 stand-in and initializes buckets. Docker Desktop/Engine can optionally launch MinIO through `docker-compose.yml`. Real S3/Wasabi-compatible storage is configured through `/storage` (global or per-project buckets); real cloud S3/Wasabi remains on the manual-verification list.

### What is the difference between LabelmeUp and labelme?

**labelme** is a single-user desktop annotation editor. **LabelmeUp** keeps that editor (`labelme-batch`) and adds a centralized server and browser dashboards for admin, lead and annotator roles, video/data assignment, upload checks, canonical dataset packaging with split uploads, immutable version history, review/rejection loops, encrypted storage profiles and QA push jobs.

### Which annotation types and project modes are supported?

- **Annotation projects** use ordered labels (for example polygons/rectangles drawn in labelme) on images and extracted video frames.
- **Classification projects** use ordered flags for image-level review decisions.
- labelme itself supports its standard shape types and JSON schema; canonical dataset packages accept images (`.jpg`, `.jpeg`, `.png`, `.bmp`, `.webp`, `.tif`, `.tiff`) with labelme annotation JSONs that contain `shapes` and a valid `imagePath`.

### How does the review and resubmission workflow work?

Annotators upload either a legacy annotation zip or a canonical dataset package. A lead reviews the whole submission or package on `/lead`, then **approves** it or **rejects** it with a required reason. Rejected work stays visible to the annotator with the rejection reason; the next upload creates **version + 1**. Approved submissions and dataset batches can then be pushed to QA as tracked jobs, with per-item copy status and retry for failed jobs.

### Can LabelmeUp use MinIO, Amazon S3 or Wasabi?

Yes, by configuration. `/storage` lets admins and leads create global or project-scoped S3-compatible configs with endpoint, public endpoint, annotation/raw/QA buckets, access key, encrypted secret and region. The effective config drives presigned URLs, dataset part/final buckets, checks and QA copies. Only the local stand-in and moto were exercised end-to-end in automated testing.

### What do I need to run LabelmeUp locally?

- Windows 10/11 with PowerShell 5.1+ (Linux/macOS shell scripts are also included)
- Python **3.11** (tested with CPython 3.11.16) and `uv` or standard `venv`/`pip`
- Two virtual environments: one for `platform-proto`, one for `labelme-batch`
- A modern browser (verified with Brave Browser)
- Optional: Docker Desktop/Engine for MinIO; `onnxruntime==1.19.2` is pinned on Windows to avoid a PyQt5 import-order crash

### Where is local data stored?

- SQLite database: `platform-proto/data/platform.db` (or your `DATABASE_URL`)
- Local S3 objects: `platform-proto/.local-s3/` by default (or `LOCAL_S3_DATA`)
- Runtime logs/PIDs: `platform-proto/.run/`
- Desktop queue and working files: `%USERPROFILE%\.labelme_platform\` (including `queue\`, `videos\`, `work\`)

Back up `platform-proto/data/` and `platform-proto/.local-s3/` to preserve local work; see [Local Mode Deep Dive](#local-mode-deep-dive--files-startup--backup).

### How do I run the automated tests?

From [`Testing & Verification`](#testing--verification):

```powershell
# Platform (from platform-proto/)
.\.venv\Scripts\python.exe -m pytest tests -q

# Desktop (from labelme-batch/)
$env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe tests\smoke_platform.py
```

### Is LabelmeUp production-ready?

No — `v0.2-proto` is a demo/acceptance prototype. It implements the end-to-end workflows and passes its automated suites, but production use requires the hardening in the [Production Deployment Guide](#production-deployment-guide) (TLS, secret management, PostgreSQL, durable workers, real object storage, observability, backups) and the manual checks listed in [What Remains Unverified](#what-remains-unverified).

---

## Troubleshooting & FAQ

### `start.bat` fails with `.venv missing`

Create the platform venv as shown in [Installation](#installation). Ensure `platform-proto\.venv\Scripts\python.exe` exists.

### `uv` prints red `NativeCommandError` but exit code is 0

`uv` writes progress to stderr; PowerShell colors it red. Check the actual exit code/output. Re-run `.\start.bat` after install.

### Docker/MinIO not found / local S3 starts instead

Expected on machines without Docker. `start.bat` uses `scripts/local_s3.py` automatically. Check `.run\local_s3.err.log` if port 9000 fails. Ensure nothing else uses port 9000 or 8000.

### Backend starts but storage calls fail

- Confirm local S3 or MinIO is listening on `127.0.0.1:9000`.
- Run `scripts/init_buckets.py`.
- Check `platform-proto/.env` `S3_ENDPOINT`, `S3_PUBLIC_ENDPOINT`, keys/region.
- For custom storage configs, run **Test** on `/storage`; verify endpoint and buckets exist.

### Browser dataset upload fails CORS/network

- Default allowed origins: `http://127.0.0.1:8000`, `http://localhost:8000`.
- If using another host/port, set `LOCAL_S3_CORS_ORIGINS` in `platform-proto/.env` (comma-separated, no trailing slash) and restart local S3/backend.
- On real S3/Wasabi/MinIO, configure bucket CORS allowing `PUT`, `GET`, `HEAD` from the dashboard origin and required headers.
- Confirm browser page origin exactly matches allowed origin (scheme/host/port).

### labelme says `Shared packaging module not found`

`labelme/platform/batch_upload.py` searches for sibling `platform-proto/shared/packaging.py`. Keep both folders siblings or set:

```powershell
$env:PLATFORM_PROTO_ROOT="C:\path\to\platform-proto"
```

before launching labelme.

### Labelme window does not show Platform menu

- Launch from `labelme-batch` with its `.venv`.
- Run offscreen smoke to confirm environment:
  ```powershell
  $env:QT_QPA_PLATFORM="offscreen"; $env:MPLBACKEND="agg"
  .\.venv\Scripts\python.exe tests\smoke_platform.py
  ```
- Check logs for app hook failure; Platform attach is guarded so labelme should still open even if platform code fails.

### labelme import/onnxruntime crash on Windows

Pin `onnxruntime==1.19.2` in the labelme venv (newer versions can access-violate when imported after PyQt5).

### Open in labelme does nothing / browser asks for app

- Run launcher registration commands from `labelme-batch/`.
- Verify dry-run command path points to existing `pythonw.exe`.
- Windows may ask for confirmation the first time a custom protocol launches; allow it.
- Use `launcher show --dry-run` to verify; `unregister` removes HKCU key.

### Upload check finds nothing

- Confirm template/prefix and date/annotator slug match actual keys.
- Project matching expects `project_<id>` path segment.
- Confirm template `storage_config_id` points to the right bucket/endpoint.
- Check object keys are under the exact prefix (case-sensitive) and bucket exists.

### Annotation JSON rejected in dataset package

- Must be labelme JSON object with `shapes` list and `imagePath`; referenced image must exist inside folder/package.
- Only images + `.json` supported; remove other files (or `.DS_Store`, hidden files are skipped by packager but nested unsupported extensions fail validation).
- Paths must be safe relative POSIX paths; no backslashes/colons/traversal.

### Offline queue did not retry

- `Platform > Queue Status` to inspect.
- Ensure backend reachable at login server URL.
- `Platform > Retry Offline Queue`; queued items stay until success.
- Check queue directory permissions/profile path.

### Reset demo data

Run `platform-proto\reset.bat` (destructive). It stops services, deletes `data/` and `.local-s3/`, restarts, re-seeds sample videos. Also clear `%USERPROFILE%\.labelme_platform\queue` manually if you want a completely fresh desktop state.

### Where is the API documentation?

`platform-proto/docs/API.md` has full endpoints, payloads, status codes and role rules. The section above is a quick index.

---

## What Remains Unverified

The following require a real GUI/cloud environment and were not fully executed in automated verification:

- **Real browser interaction:** drag/folder selection, file upload clicks, `window.prompt` review dialogs, and browser → custom-protocol handoff. Dashboard JS was syntax-checked and packaged through a Node harness; local S3 CORS preflight and all server/API flows were exercised live in e2e.
- **Actual Windows registry write / OS protocol prompt:** launcher was verified via fake-`winreg` tests, dry-run JSON and local HTTP token tests; the registry was not modified during verification.
- **Real-display labelme interactive dialogs and mouse-drawn annotations:** real controller logic is tested headless (including live dataset upload and offline retry) and MainWindow smoke runs offscreen.
- **Real MinIO/Wasabi/AWS S3:** all runs used `scripts/local_s3.py` and moto; signature verification, real bucket policies/CORS and cloud latency were not exercised end-to-end.
- **Real network partition:** offline behavior was tested with a live refused endpoint (`http://127.0.0.1:1`), not an actual cable/Wi‑Fi outage.
- **Large-scale behavior:** multi-GiB packages, thousands of simultaneous parts/uploads, long-lived multi-user load and production database concurrency were not load-tested.
- **Docker Compose MinIO path:** compose file is provided; Docker was not installed on the verification machine.

Manual checks are documented in `platform-proto/docs/MANUAL_TEST.md` and `labelme-batch/docs/PLATFORM.md`; automated results are in both `docs/VERIFY.md` files.

---

## Known Limitations

- Prototype single-process app with SQLite; no HA, migrations framework or automatic backups.
- Local S3 stand-in does not enforce auth/signatures; dev-only. MinIO compose credentials are dev-only.
- Synchronous QA push, scan, upload merge and in-memory package handling can be slow/memory-heavy for large data.
- No server-side antivirus/archive-bomb protection; canonical dataset validation is structural, legacy submission validation is lighter.
- No pagination in pages; bulk review/batch downloads capped at 200 selected IDs; browser/package memory limits apply.
- Browser JWT in `localStorage`; no refresh/rotation/SSO/MFA/rate limits/CSRF/CSP/HTTPS in prototype.
- Fernet key rotation/re-encryption is manual.
- Plain HTML/JS pages use prompt/alert/confirm dialogs; no visual audit viewer (audit is API).
- No project/video delete UI for lead/annotator; labels are project-level.
- Time/date filtering uses naive UTC timestamps and inclusive UTC date ranges.
- Windows-only automatic protocol registration; Linux/macOS launcher registration is not implemented.

---

## Documentation Map

Inside the repository:

- [`docs/assets/`](docs/assets/) — README hero banner and real screenshots of the labelme-batch desktop client and platform dashboards (seeded local demo data).
- [`platform-proto/README.md`](platform-proto/README.md) — platform-focused README with architecture, quick start, demo click-path, screenshots checklist, production change list.
- [`platform-proto/docs/API.md`](platform-proto/docs/API.md) — complete endpoint reference with payloads, status codes, roles and I2 details.
- [`platform-proto/docs/PROGRESS.md`](platform-proto/docs/PROGRESS.md) — phase-by-phase implementation log (v0.1 phases 0–7 + I2-0…I2-6).
- [`platform-proto/docs/DECISIONS.md`](platform-proto/docs/DECISIONS.md) — engineering decisions and rationale across v0.1 and Iteration 2.
- [`platform-proto/docs/VERIFY.md`](platform-proto/docs/VERIFY.md) — test commands, exact results, coverage and unverified items.
- [`platform-proto/docs/MANUAL_TEST.md`](platform-proto/docs/MANUAL_TEST.md) — manual acceptance/demo checklist including Iteration 2 browser/protocol checks.
- [`labelme-batch/docs/PLATFORM.md`](labelme-batch/docs/PLATFORM.md) — Platform menu, dataset package upload, launch tokens, offline queue, manual tests.
- [`labelme-batch/docs/FEATURES.md`](labelme-batch/docs/FEATURES.md) — detailed Batch menu feature inventory and edge cases.
- [`labelme-batch/docs/VERIFY.md`](labelme-batch/docs/VERIFY.md) — labelme test/smoke/e2e verification results.
- [`labelme-batch/docs/PROGRESS.md`](labelme-batch/docs/PROGRESS.md) and [`DECISIONS.md`](labelme-batch/docs/DECISIONS.md) — Batch feature build history/decisions.
- [`labelme-batch/docs/MANUAL_TEST.md`](labelme-batch/docs/MANUAL_TEST.md) — interactive labelme Batch/Platform manual checklist.

---

## Credits, Upstream & License

- **labelme-batch** is built on [labelme](https://github.com/wkentaro/labelme) **v5.4.1** by Kentaro Wada and contributors (GPL-3.0). Upstream license and copyright notices are preserved in `labelme-batch/LICENSE`.
- The Batch menu is a native, crash-safe reimplementation inspired by the user's standalone reference script in `labelme-batch/reference/NewVersionlabelmesupport_padded.py` (kept read-only and never imported/run by the app).
- **platform-proto** is an original offline-first FastAPI/SQLite/S3-compatible platform prototype built for this project.
- Combined repository distribution is under **GNU General Public License v3.0** because it includes labelme-derived code. See [`LICENSE`](LICENSE) and `labelme-batch/LICENSE`.

If you use or adapt this project, please keep upstream labelme notices and comply with GPL-3.0 when distributing modified versions.

---

## Project Status

- **Version snapshot:** `v0.2-proto` (platform phase I2-6; labelme Batch menu + Platform integration complete).
- **Automated verification:** platform 52 tests, extended live e2e PASS, labelme 163 tests, offscreen smoke PASS.
- **Scope:** prototype/demo/acceptance; see [Production Deployment Guide](#production-deployment-guide) before exposing to real users/data.
- **Contributions / forks:** fork and adapt; keep secrets/env/private data out of git and preserve upstream license notices.
