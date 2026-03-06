# NAMMUDE GYM Management System

A Flask-based gym management system for tracking members, trainers, attendance, payments, and equipment bookings.

## Setup Instructions

1. **Install Dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Initialize the Database:**
   ```bash
   export FLASK_APP=app.py
   flask init-db
   ```

3. **Run the App:**
   ```bash
   python app.py
   ```

## Deployment on PythonAnywhere

1. **Upload or Git Clone** this repository to your PythonAnywhere account.
2. **Create a virtual environment:**
   ```bash
   mkvirtualenv --python=/usr/bin/python3.10 gym-env
   pip install -r requirements.txt
   ```
3. **Initialize the database** in the PythonAnywhere console:
   ```bash
   export FLASK_APP=app.py
   flask init-db
   ```
4. **Configure your WSGI file** on the Web tab to point to this folder.

## Deployment on Heroku/Render

- This project is git-ready.
- Remember to set your environment variables for `SECRET_KEY`.
- For persistent storage on Heroku, you MUST switch back to a remote MySQL/Postgres database (SQLite files are deleted every 24 hours on Heroku).
