# Intelligent Sentinel

Intelligent Sentinel is a final-year project for camera monitoring. The Angular console provides live views, person enrollment, recognition events, and alerts. The FastAPI backend uses PostgreSQL for application data and DeepFace for face recognition.

| Folder | Contents |
| --- | --- |
| `intelligent-sentinel/` | Angular frontend |
| `sentinel-backend/` | FastAPI backend, PostgreSQL models, and integration tests |

## Set up on a teammate’s laptop

The commands below use Windows PowerShell. Install Git, Node.js 24.15 or later within the 24.x series with npm, Python 3.13 (64-bit), and PostgreSQL. A webcam is needed to try the live camera features. If the GitHub repository is private, sign in with an account that has collaborator access.

### 1. Clone the repository

```powershell
git clone https://github.com/sajeel-analyst45/Fyp.git
cd Fyp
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
