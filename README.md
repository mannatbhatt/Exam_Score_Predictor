# Student Support Platform
Predict exam scores, spot students who need help, and suggest next steps.

## Features
- Teacher: upload CSV, Excel or PDF, view charts and records, assign suggestions, get notifications.
- Student: join with a class code and student ID, see scores, update study habits.

## Built with
FastAPI, scikit-learn, pandas, Supabase (PostgreSQL), Plotly, HTML/JavaScript. Hosted on Render.

## Run locally
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe -m uvicorn app:app

Open http://127.0.0.1:8000. Set DATABASE_URL to use Supabase; otherwise a local data.db is used.
New teacher accounts need their role changed from pending to teacher in the roles table.

## File columns
id, hours_studied (0-10), attendance (40-100), sleep_hours (3-10),
previous_score (20-100), assignments_done (0-100)

## Limits
- The model is trained on synthetic data. Do not use its predictions for real decisions.
- Anyone with a class code can claim an unused student ID.
- No password reset or login attempt limit yet. Do not use real student data.
- Uploading a new file replaces students' saved updates.
