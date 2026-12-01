"""EduCloud - cloud-based e-learning resource management platform.

Flask (web app / SaaS front end) + SQLite (metadata) + Amazon S3 (file storage).
"""
import mimetypes
import os
import secrets
import sqlite3
from functools import wraps

from botocore.exceptions import BotoCoreError, ClientError
from flask import (Flask, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import storage
from config import Config
from db import get_db, init_app

app = Flask(__name__)
app.config.from_object(Config)
init_app(app)

# ----------------------------------------------------------------------------
# Reusable SQL
# ----------------------------------------------------------------------------
MATERIAL_QUERY = """
    SELECT m.id, m.title, m.description, m.original_filename, m.size_bytes,
           m.uploaded_at, m.uploaded_by, m.download_count, m.topic_id,
           t.name AS topic_name, s.id AS subject_id, s.name AS subject_name,
           u.name AS teacher_name
    FROM materials m
    JOIN topics t   ON t.id = m.topic_id
    JOIN subjects s ON s.id = t.subject_id
    JOIN users u    ON u.id = m.uploaded_by
"""
NEWEST_FIRST = " ORDER BY m.uploaded_at DESC, m.id DESC"

SUBJECT_QUERY = """
    SELECT s.id, s.name, s.description,
           (SELECT COUNT(*) FROM topics t WHERE t.subject_id = s.id) AS topic_count,
           (SELECT COUNT(*) FROM materials m JOIN topics t ON t.id = m.topic_id
             WHERE t.subject_id = s.id) AS material_count
    FROM subjects s
    ORDER BY s.name
"""


# ----------------------------------------------------------------------------
# Request hooks, security helpers and template helpers
# ----------------------------------------------------------------------------
@app.before_request
def load_logged_in_user():
    """Make the logged-in user available as g.user (None if nobody is logged in)."""
    g.user = None
    if request.endpoint == "static":
        return
    user_id = session.get("user_id")
    if user_id is not None:
        g.user = get_db().execute(
            "SELECT id, name, email, role FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if g.user is None:      # account was deleted: drop the stale session
            session.clear()


def csrf_token():
    """One random token per session, embedded in every form."""
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def check_csrf():
    """Reject POST requests that do not carry the session's CSRF token."""
    if request.method == "POST":
        expected = session.get("_csrf")
        sent = request.form.get("_csrf", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid or missing security token. Reload the page and try again.")


@app.template_filter("filesize")
def filesize(num_bytes):
    size = float(num_bytes)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


@app.errorhandler(HTTPException)
def handle_http_error(error):
    message = error.description
    if error.code == 413:
        message = "That file is too large. The limit is 25 MB."
    return render_template("error.html", code=error.code, message=message), error.code


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(role):
    """Allow only users with the given role ('teacher' or 'student')."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                flash("Please log in to continue.", "warning")
                return redirect(url_for("login"))
            if g.user["role"] != role:
                abort(403, "This page is only available to " + role + "s.")
            return view(*args, **kwargs)
        return wrapped
    return decorator


def home_url_for(user):
    return url_for("teacher_dashboard" if user["role"] == "teacher" else "student_dashboard")


def allowed_file(filename):
    return "." in filename and \
        filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXTENSIONS"]


# ----------------------------------------------------------------------------
# Authentication
# ----------------------------------------------------------------------------
@app.route("/")
def index():
    if g.user:
        return redirect(home_url_for(g.user))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(home_url_for(g.user))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "student")
        invite = request.form.get("invite_code", "").strip()

        error = None
        if not name or not email or not password:
            error = "Name, email and password are required."
        elif len(name) > 80 or len(email) > 120:
            error = "Name or email is too long."
        elif "@" not in email or "." not in email.split("@")[-1]:
            error = "Enter a valid email address."
        elif len(password) < 8:
            error = "Password must be at least 8 characters."
        elif role not in ("student", "teacher"):
            error = "Choose a valid role."
        elif role == "teacher" and invite != app.config["TEACHER_INVITE_CODE"]:
            error = "The teacher invite code is incorrect."

        if error is None:
            db = get_db()
            try:
                db.execute(
                    "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)",
                    (name, email, generate_password_hash(password), role),
                )
                db.commit()
            except sqlite3.IntegrityError:
                error = "That email address is already registered."
            else:
                flash("Account created. You can log in now.", "success")
                return redirect(url_for("login"))
        flash(error, "danger")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_url_for(g.user))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Incorrect email or password.", "danger")
        else:
            session.clear()                  # start a fresh session after login
            session["user_id"] = user["id"]
            flash(f"Welcome back, {user['name']}.", "success")
            return redirect(home_url_for(user))
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


# ----------------------------------------------------------------------------
# Student interface + browsing (both roles can browse)
# ----------------------------------------------------------------------------
@app.route("/student")
@role_required("student")
def student_dashboard():
    db = get_db()
    subjects = db.execute(SUBJECT_QUERY).fetchall()
    recent = db.execute(MATERIAL_QUERY + NEWEST_FIRST + " LIMIT 8").fetchall()
    return render_template("student_dashboard.html", subjects=subjects, materials=recent)


@app.route("/subjects")
@login_required
def subjects():
    rows = get_db().execute(SUBJECT_QUERY).fetchall()
    return render_template("subjects.html", subjects=rows)


@app.route("/subjects/<int:subject_id>")
@login_required
def subject_detail(subject_id):
    db = get_db()
    subject = db.execute("SELECT * FROM subjects WHERE id = ?", (subject_id,)).fetchone()
    if subject is None:
        abort(404, "Subject not found.")
    topics = db.execute(
        """SELECT t.id, t.name,
                  (SELECT COUNT(*) FROM materials m WHERE m.topic_id = t.id) AS material_count
           FROM topics t WHERE t.subject_id = ? ORDER BY t.name""",
        (subject_id,),
    ).fetchall()
    return render_template("subject.html", subject=subject, topics=topics)


@app.route("/topics/<int:topic_id>")
@login_required
def topic_detail(topic_id):
    db = get_db()
    topic = db.execute(
        """SELECT t.id, t.name, s.id AS subject_id, s.name AS subject_name
           FROM topics t JOIN subjects s ON s.id = t.subject_id WHERE t.id = ?""",
        (topic_id,),
    ).fetchone()
    if topic is None:
        abort(404, "Topic not found.")
    materials = db.execute(
        MATERIAL_QUERY + " WHERE m.topic_id = ?" + NEWEST_FIRST, (topic_id,)
    ).fetchall()
    return render_template("topic.html", topic=topic, materials=materials)


@app.route("/search")
@login_required
def search():
    q = request.args.get("q", "").strip()
    results = []
    if q:
        like = f"%{q}%"
        results = get_db().execute(
            MATERIAL_QUERY
            + " WHERE m.title LIKE ? OR m.description LIKE ? OR t.name LIKE ? OR s.name LIKE ?"
            + NEWEST_FIRST,
            (like, like, like, like),
        ).fetchall()
    return render_template("search.html", q=q, materials=results)


@app.route("/download/<int:material_id>")
@login_required
def download(material_id):
    db = get_db()
    material = db.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
    if material is None:
        abort(404, "Material not found.")
    try:
        url = storage.presigned_download_url(material["s3_key"], material["original_filename"])
    except (BotoCoreError, ClientError):
        app.logger.exception("Could not create download link")
        flash("Could not create the download link. Please try again later.", "danger")
        return redirect(url_for("topic_detail", topic_id=material["topic_id"]))
    db.execute("UPDATE materials SET download_count = download_count + 1 WHERE id = ?",
               (material_id,))
    db.commit()
    return redirect(url)       # the browser now downloads straight from Amazon S3


# ----------------------------------------------------------------------------
# Teacher interface
# ----------------------------------------------------------------------------
@app.route("/teacher")
@role_required("teacher")
def teacher_dashboard():
    db = get_db()
    uid = g.user["id"]
    my_materials = db.execute(
        MATERIAL_QUERY + " WHERE m.uploaded_by = ?" + NEWEST_FIRST, (uid,)
    ).fetchall()
    stats = db.execute(
        """SELECT COUNT(*) AS files,
                  COALESCE(SUM(download_count), 0) AS downloads,
                  COALESCE(SUM(size_bytes), 0) AS total_bytes
           FROM materials WHERE uploaded_by = ?""",
        (uid,),
    ).fetchone()
    subjects = db.execute("SELECT id, name FROM subjects ORDER BY name").fetchall()
    return render_template("teacher_dashboard.html", materials=my_materials,
                           stats=stats, subjects=subjects)


@app.post("/teacher/subjects")
@role_required("teacher")
def create_subject():
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    if not name or len(name) > 100 or len(description) > 300:
        flash("Enter a subject name (max 100 characters) and an optional short description.", "danger")
    else:
        db = get_db()
        try:
            db.execute("INSERT INTO subjects (name, description, created_by) VALUES (?, ?, ?)",
                       (name, description, g.user["id"]))
            db.commit()
            flash(f"Subject \"{name}\" created.", "success")
        except sqlite3.IntegrityError:
            flash("A subject with that name already exists.", "danger")
    return redirect(url_for("teacher_dashboard"))


@app.post("/teacher/topics")
@role_required("teacher")
def create_topic():
    name = request.form.get("name", "").strip()
    subject_id = request.form.get("subject_id", type=int)
    db = get_db()
    subject = db.execute("SELECT id FROM subjects WHERE id = ?", (subject_id,)).fetchone() \
        if subject_id else None
    if subject is None or not name or len(name) > 100:
        flash("Choose a subject and enter a topic name (max 100 characters).", "danger")
    else:
        try:
            db.execute("INSERT INTO topics (subject_id, name, created_by) VALUES (?, ?, ?)",
                       (subject_id, name, g.user["id"]))
            db.commit()
            flash(f"Topic \"{name}\" added.", "success")
        except sqlite3.IntegrityError:
            flash("That subject already has a topic with this name.", "danger")
    return redirect(url_for("teacher_dashboard"))


@app.route("/teacher/upload", methods=["GET", "POST"])
@role_required("teacher")
def upload():
    db = get_db()
    topics = [dict(row) for row in db.execute(
        """SELECT t.id, t.name, s.name AS subject_name
           FROM topics t JOIN subjects s ON s.id = t.subject_id
           ORDER BY s.name, t.name""")]

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        topic_id = request.form.get("topic_id", type=int)
        file = request.files.get("file")

        topic = db.execute("SELECT id, subject_id FROM topics WHERE id = ?",
                           (topic_id,)).fetchone() if topic_id else None
        filename = secure_filename(file.filename) if file and file.filename else ""

        error = None
        if not title or len(title) > 150:
            error = "Enter a title (max 150 characters)."
        elif len(description) > 500:
            error = "The description can be at most 500 characters."
        elif topic is None:
            error = "Choose a topic. Create subjects and topics on your dashboard first."
        elif not filename:
            error = "Choose a file. Its name must contain letters or digits."
        elif not allowed_file(filename):
            error = "This file type is not allowed."

        if error is None:
            key = storage.build_key(topic["subject_id"], topic["id"], filename)
            stream = file.stream
            stream.seek(0, os.SEEK_END)          # measure the file size
            size = stream.tell()
            stream.seek(0)                       # rewind before uploading
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
            try:
                storage.upload_file(stream, key, content_type)
            except (BotoCoreError, ClientError):
                app.logger.exception("S3 upload failed")
                error = "Upload to cloud storage failed. Check the AWS settings and try again."

        if error is None:
            try:
                db.execute(
                    """INSERT INTO materials (title, description, original_filename, s3_key,
                                              content_type, size_bytes, topic_id, uploaded_by)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (title, description, filename, key, content_type, size,
                     topic["id"], g.user["id"]),
                )
                db.commit()
            except sqlite3.Error:
                app.logger.exception("Saving the material record failed")
                try:                              # do not leave an orphan file in S3
                    storage.delete_file(key)
                except (BotoCoreError, ClientError):
                    app.logger.exception("Could not remove orphan object %s", key)
                error = "Could not save the material. Please try again."

        if error is None:
            flash(f"\"{title}\" was uploaded.", "success")
            return redirect(url_for("teacher_dashboard"))
        flash(error, "danger")

    return render_template(
        "upload.html", topics=topics,
        form=request.form if request.method == "POST" else {},
        allowed=", ".join(sorted(app.config["ALLOWED_EXTENSIONS"])),
    )


@app.post("/teacher/materials/<int:material_id>/delete")
@role_required("teacher")
def delete_material(material_id):
    db = get_db()
    material = db.execute("SELECT id, title, s3_key, uploaded_by FROM materials WHERE id = ?",
                          (material_id,)).fetchone()
    if material is None:
        abort(404, "Material not found.")
    if material["uploaded_by"] != g.user["id"]:
        abort(403, "You can only delete materials that you uploaded.")
    try:
        storage.delete_file(material["s3_key"])
    except (BotoCoreError, ClientError):
        app.logger.exception("S3 delete failed")
        flash("Could not delete the file from cloud storage. Nothing was changed.", "danger")
        return redirect(url_for("teacher_dashboard"))
    db.execute("DELETE FROM materials WHERE id = ?", (material_id,))
    db.commit()
    flash(f"\"{material['title']}\" was deleted.", "success")
    return redirect(url_for("teacher_dashboard"))


if __name__ == "__main__":
    # host 0.0.0.0 lets your Windows/Mac host reach the app inside the VM.
    # debug=True is for development only - never use it on a public server.
    app.run(host="0.0.0.0", port=5000, debug=True)
