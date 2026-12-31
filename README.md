# Intelligent Sentinel

**An intelligent security camera console for monitoring entrances, reviewing unfamiliar faces and notifying selected people.** This final-year project combines an Angular dashboard, a Python recognition service and a PostgreSQL event history.

![Two camera sources feed FastAPI and Facenet512. Live labels go to the console while confirmed sightings and alerts go to PostgreSQL.](docs/camera-flow.svg)

[Walkthrough](#a-visit-at-the-front-gate) · [Recognition](#how-a-face-becomes-a-match) · [Architecture](#engineering-guide) · [Setup](#local-setup) · [Testing](#verification-and-troubleshooting)

## A visit at the front gate

Imagine a receptionist monitoring a gate and a lobby. An administrator enrolls Sam, marks the profile **Known But Restricted** and sets a gate alert for the duty officer. Here is what happens when someone approaches.

1. **Watch.** A face appears in the live view. Sentinel draws a box and shows a possible name or **Unknown person**. A label can change as the camera gets a clearer view.
2. **Confirm.** If the gate reports Sam in two consecutive analyses, Sentinel can save a sighting with the time, camera, label, status and match distance.
3. **Notify.** An enabled rule for Sam at the gate creates a critical inbox alert if its cooldown has expired. The same rule would skip a lobby sighting. The officer can read the alert without access to the camera controls.
4. **Review.** If the system cannot make a clear match, the administrator can inspect the unfamiliar sighting, link it to an existing person or dismiss it. A review records a human decision. It does not train the model.

The example uses fictional people. The diagrams explain the implementation and contain no camera footage. **Unknown means the software could not identify the face.** Lighting, pose, occlusion and an incomplete enrollment library can all affect the result. Verify consequential decisions with a person.

```mermaid
flowchart TD
    A[Face detected] --> B[Display current label]
    B --> C{Same camera and identity key twice in a row?}
    C -->|No| D[Wait for another analysis]
    C -->|Yes| E{Saved within 15 seconds?}
    E -->|Yes| D
    E -->|No| F[Save sighting]
    F --> G{Matched profile?}
    G -->|No| H[Save a face crop when available]
    H --> I[Administrator identifies or dismisses]
    G -->|Yes| J{Enabled rule covers camera and cooldown expired?}
    J -->|No| K[Keep history only]
    J -->|Yes| L{Known But Restricted?}
    L -->|Yes| M[Critical inbox alert]
    L -->|No| N[Informational inbox alert]
```

## What each person can do

| Role | Typical workflow |
| --- | --- |
| Administrator | Register cameras, view the dashboard, enroll people, assign recipients, review sightings and export a password-protected PDF dossier. |
| Invited recipient | Sign up with an invitation, open the private notification inbox, mark alerts read or remove them, and manage account settings. |

**People and accounts serve different purposes.** A person is someone the camera may recognize. An account signs in to the console. A recipient connects alert rules to an inbox. Enrolling a face does not grant a login.

- **Profiles** support Known, Family Member, Known But Restricted and Unknown. Administrators can store department, phone and clearance details such as property and zones. Clearance records do not operate a physical lock.
- **Camera controls** include JPEG snapshots, alarm controls and a microphone intercom. Intercom audio travels between connected clients on the same camera channel. The action log records snapshot and alarm/intercom start or stop actions. Physical sirens and camera speakers would need their own integration.
- **Notifications** are stored in the application and refreshed by the console. An enrollment recipient can create a rule across cameras. The rules API also supports camera-specific rules. The default rule cooldown is 300 seconds, configurable from 1 to 86,400 seconds. An all-camera rule shares its cooldown across locations.

## How a face becomes a match

An enrollment photo must contain exactly one detectable face. The backend limits image input to 5 MiB. DeepFace uses OpenCV detection and alignment with Facenet512 to turn the face into a list of 512 numbers called an **embedding**. Normalization puts vectors on the same scale. A profile without a usable template cannot be recognized by name.

For each face in a live image, the backend loads compatible templates, excluding profiles marked Unknown. It calculates cosine distance as `1 - dot(normalized template, normalized face)`. Smaller distances indicate closer matches. The score is a distance, never a percentage probability.

| Illustrative best distance | Next different person | Returned label | Reason |
| --- | --- | --- | --- |
| 0.18 | 0.31 | Best candidate | Distance at most 0.30 and lead at least 0.05 |
| 0.18 | 0.21 | Unknown person | Two people are too close to distinguish |
| 0.36 | 0.55 | Unknown person | Best distance exceeds 0.30 |
| 0.24 | None | Best candidate | Only one identity is available and passes the distance test |

The comparison skips additional templates belonging to the best candidate when looking for a competing identity. An empty gallery yields no match. These examples explain the [implemented thresholds](sentinel-backend/sentinel/recognition.py). Accuracy on a specific camera requires separate evaluation.

**Two timing rules answer different questions.** The 15-second window limits repeated sightings per camera and identity within a worker or WebSocket connection. The longer database rule cooldown limits messages. A person who stays in view may generate multiple sightings before another alert. Unmatched faces share a null identity key on each camera, so different visitors can be grouped together. Sighting totals cannot reliably count unique visitors.

## Engineering guide

| Camera path | Capture and transport | Operational behavior |
| --- | --- | --- |
| Browser | Browser camera permission, encoded frames over `/ws/surveillance`, JSON results with boxes, labels, status and distance | Requires an active sending client. Storage failures can return a warning alongside live detections. |
| Server | OpenCV opens a local device index from 0 to 31. A background thread annotates frames and exposes an MJPEG stream and JPEG snapshots. | Registered inputs restart with the backend. The worker retries disconnected devices, scales large frames to a maximum side of 1280 pixels and treats frames older than five seconds as stale. |

The server worker waits 0.35 seconds after processing a frame. Actual throughput depends on inference time and hardware. Use one backend process for local devices because each process starts its own monitor registry. The input API supports local devices. Network RTSP ingestion and continuous video archival are outside the implemented pipeline.

### Data relationships

```mermaid
erDiagram
    PERSON ||--o{ FACE_TEMPLATE : has
    PERSON ||--o{ ALERT_RULE : triggers
    RECIPIENT ||--o{ ALERT_RULE : receives
    CAMERA o|--o{ ALERT_RULE : scopes
    CAMERA o|--o{ DETECTION_EVENT : captures
    PERSON o|--o{ DETECTION_EVENT : matches
    DETECTION_EVENT ||--o| SIGHTING_THUMBNAIL : illustrates
    DETECTION_EVENT ||--o| SIGHTING_REVIEW : resolves
    DETECTION_EVENT o|--o{ ALERT : generates
    RECIPIENT ||--o{ ALERT : receives
    ACCOUNT ||--o{ ACCOUNT_SESSION : opens
    ACCOUNT ||--o{ PASSKEY : registers
```

PostgreSQL stores embeddings, model versions, sightings, unknown-face JPEG crops, review decisions, clearances, accounts and alert state. Enrollment and account JPEGs live under `sentinel-backend/enrolled_faces/avatars/`. Back up the database and avatar directory together if records must be recoverable. Keep both private.

### Source and API map

| Area | Main entry points and responsibility |
| --- | --- |
| [Angular console](intelligent-sentinel/src/app/app.ts) | [Template](intelligent-sentinel/src/app/app.html), dashboard, forms, camera lifecycle, polling and downloads |
| [Client API](intelligent-sentinel/src/app/core/sentinel-api.service.ts) | [Typed contracts](intelligent-sentinel/src/app/core/contracts.ts), HTTP calls and [intercom](intelligent-sentinel/src/app/core/local-intercom.ts) |
| [FastAPI app](sentinel-backend/sentinel/app.py) | Startup, origin checks, router registration, avatars, health and optional built frontend |
| [Database](sentinel-backend/sentinel/database.py) | SQLAlchemy models, PostgreSQL connection and sessions. Root backend database.py and model.py re-export package code. |
| [Accounts](sentinel-backend/sentinel/api/accounts.py) and [passkeys](sentinel-backend/sentinel/api/passkeys.py) | `/api/account/*` setup, signup, login, recovery, invites and settings. `/api/passkeys/*` registration and login challenges |
| [Cameras](sentinel-backend/sentinel/api/cameras.py) and [workers](sentinel-backend/sentinel/monitor.py) | `/api/cameras`, `/{camera_id}/stream` and `/{camera_id}/snapshot` under the camera collection |
| [People](sentinel-backend/sentinel/api/people.py) | `POST /api/enroll`, `GET /api/people`, profile status changes and deletion |
| [Surveillance](sentinel-backend/sentinel/api/surveillance.py) and [alerts](sentinel-backend/sentinel/api/alerts.py) | Event transactions, rule evaluation, `/api/alert-rules`, `/api/alerts` and read state |
| [Operations](sentinel-backend/sentinel/api/operations.py) | `/api/overview`, `/api/sightings/*`, person history, clearance, dossiers and camera actions |
| [Intercom relay](sentinel-backend/sentinel/api/intercom.py) | `/ws/intercom/{camera_label}` carries audio separately from surveillance frames |

### Access and privacy

The [security module](sentinel-backend/sentinel/security.py) uses salted scrypt password hashes and server-side sessions with hashed tokens. The first administrator should complete setup locally and keep the recovery code private. Subsequent recipient accounts use invitations. WebAuthn passkeys provide an additional sign-in option.

Before use with real people, establish permission to collect images, limit access and define retention and deletion procedures for photos, templates, reports, backups and sightings. Keep development services local. Review HTTPS, WebSocket origins, account permissions and logging before exposing the service. The matching pipeline has no demonstrated liveness check or measured deployment accuracy.

## Local setup

These instructions are for teammates who want to reproduce the project later. The walkthrough above requires no installation.

The commands below use Windows PowerShell. Install Git, Node.js 24.15 or later within the 24.x series with npm, Python 3.13 (64-bit), and PostgreSQL. A webcam is needed to try the live camera features. If the GitHub repository is private, sign in with an account that has collaborator access.

### 1. Clone the repository

```powershell
git clone https://github.com/BYDiii-Hashmanii/Advanced_Security_camera_system.git
cd Advanced_Security_camera_system
```

### 2. Create a local database

Start PostgreSQL and connect as your local PostgreSQL administrator using **SQL Shell (psql)** or pgAdmin’s Query Tool. Run these statements, using a password you choose in place of `CHANGE_ME`.

```sql
CREATE ROLE sentinel_app WITH LOGIN PASSWORD 'CHANGE_ME';
CREATE DATABASE sentinel_fyp OWNER sentinel_app;
```

### 3. Run the backend

From the repository root, run the following in PowerShell.

```powershell
cd sentinel-backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

In `.env`, replace `CHANGE_ME` in `DATABASE_URL` with the password from step 2. Use URL encoding for special characters in that password, for example `%40` for `@`. Adjust the host or port if your local PostgreSQL settings differ. Save the file and start the server.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

FastAPI creates the database tables at startup. Open <http://127.0.0.1:8000/api/health> to check that the backend and database are connected. Keep this terminal open.

### 4. Run the frontend

Open a second PowerShell terminal in the repository root.

```powershell
cd intelligent-sentinel
npm.cmd ci
npm.cmd start
```

Open <http://localhost:4200>. Angular forwards API requests to the backend on port `8000`. On a fresh database, use the sign-up screen on the same laptop to create the first administrator and save the recovery code. If prompted, allow camera access in the browser.

### Face recognition setup

For face enrollment and recognition, download the [Facenet512 model weights](https://github.com/serengil/deepface_models/releases/download/v1.0/facenet512_weights.h5) and save `facenet512_weights.h5` in `$env:USERPROFILE\.deepface\weights`. To use a different location, set `DEEPFACE_HOME` in `sentinel-backend/.env` to the parent directory of `.deepface`, then restart the backend.

## Pull later updates

From the root of the existing clone, run `git status` to check for unfinished work. Commit or stash your changes if needed, then update `main`.

```powershell
git switch main
git pull --ff-only origin main
```

If `intelligent-sentinel/package-lock.json` changes, rerun `npm.cmd ci` in the frontend folder. If `sentinel-backend/requirements.txt` changes, rerun the backend pip install command. Restart both servers after an update. If `--ff-only` reports that your local `main` has diverged, coordinate with the team before reconciling the branches.

Keep your `.env`, local database, and enrolled face data on your laptop. Each teammate sets up their own local database and configuration.

## Verification and troubleshooting

The [backend integration test](sentinel-backend/tests/test_console.py) exercises administrator workflows and recipient isolation using a temporary PostgreSQL schema. Use a dedicated test database with schema creation rights. The [Angular specs](intelligent-sentinel/src/app/app.spec.ts) cover signup errors, dashboard totals and recipient navigation. These checks do not establish real-world recognition accuracy.

```powershell
# From sentinel-backend with the virtual environment prepared
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests

# From intelligent-sentinel
npm.cmd test -- --watch=false
npm.cmd run build
```

FastAPI can serve the compiled console from `intelligent-sentinel/dist/intelligent-sentinel/browser` when its index file exists at startup. Set `SENTINEL_FRONTEND_DIR` to override the directory. Startup creates missing tables. Plan migrations separately for changes to existing tables.

| Symptom | First checks |
| --- | --- |
| Health endpoint fails | Check PostgreSQL, database ownership, URL encoding and the backend environment file. Health checks database connectivity only. |
| Camera shows no picture | Check browser permission or server device index and whether another application holds the camera. |
| Video works but faces have no labels | Check model weights, server logs and image quality. Server video can continue when recognition fails. |
| A label appears without a saved event | Check consecutive analyses, the 15-second window and storage warnings. |
| Sighting exists without an alert | Check the matched ID, enabled rule, camera scope, cooldown and signed-in recipient. |
