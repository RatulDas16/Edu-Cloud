"""Optional end-to-end test using a fake S3 (moto). Run: python smoke_test.py
Needs:  pip install moto[s3]
"""
import io
import os
import tempfile

# Fake settings so the test never touches your real AWS account.
os.environ.update({
    "SECRET_KEY": "test-secret", "S3_BUCKET": "test-bucket", "TEACHER_INVITE_CODE": "INVITE",
    "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_REGION": "ap-south-1",
    "DATABASE_PATH": os.path.join(tempfile.mkdtemp(), "test.db"),
})

import boto3
from moto import mock_aws

from app import app
from db import get_db


def post(client, url, data, **kw):
    with client.session_transaction() as s:
        s["_csrf"] = "tok"
    data["_csrf"] = "tok"
    return client.post(url, data=data, **kw)


with mock_aws():
    boto3.client("s3", region_name="ap-south-1").create_bucket(
        Bucket="test-bucket", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    with app.app_context():
        with app.open_resource("schema.sql") as f:
            get_db().executescript(f.read().decode())

    teacher, student = app.test_client(), app.test_client()

    # registration rules
    r = post(teacher, "/register", {"name": "T", "email": "t@x.com", "password": "password1",
                                    "role": "teacher", "invite_code": "WRONG"})
    assert b"invite code is incorrect" in r.data
    r = post(teacher, "/register", {"name": "Tina", "email": "t@x.com", "password": "password1",
                                    "role": "teacher", "invite_code": "INVITE"})
    assert r.status_code == 302
    post(student, "/register", {"name": "Sam", "email": "s@x.com", "password": "password1", "role": "student"})
    assert post(teacher, "/login", {"email": "t@x.com", "password": "bad"}).status_code == 200
    assert post(teacher, "/login", {"email": "t@x.com", "password": "password1"}).status_code == 302
    assert post(student, "/login", {"email": "s@x.com", "password": "password1"}).status_code == 302

    # CSRF + role protection
    assert teacher.post("/teacher/subjects", data={"name": "X"}).status_code == 400
    assert student.get("/teacher").status_code == 403
    assert student.get("/teacher/upload").status_code == 403

    # teacher builds the structure and uploads
    post(teacher, "/teacher/subjects", {"name": "Physics", "description": "Mechanics and more"})
    post(teacher, "/teacher/topics", {"subject_id": "1", "name": "Newton's laws"})
    assert b"Physics" in teacher.get("/teacher").data
    assert b"optgroup" in teacher.get("/teacher/upload").data
    r = post(teacher, "/teacher/upload", {"title": "Laws notes", "description": "PDF notes", "topic_id": "1",
                                          "file": (io.BytesIO(b"%PDF-1.4 hello"), "notes 1.pdf")},
             content_type="multipart/form-data")
    assert r.status_code == 302, r.data
    r = post(teacher, "/teacher/upload", {"title": "Bad", "topic_id": "1",
                                          "file": (io.BytesIO(b"MZ"), "virus.exe")},
             content_type="multipart/form-data")
    assert b"not allowed" in r.data

    keys = [o["Key"] for o in boto3.client("s3", region_name="ap-south-1")
            .list_objects_v2(Bucket="test-bucket")["Contents"]]
    print("S3 objects:", keys)
    assert len(keys) == 1 and keys[0].startswith("materials/1/1/") and keys[0].endswith("_notes_1.pdf")

    # student browses, searches, downloads
    assert b"Newton" in student.get("/subjects/1").data
    assert b"Laws notes" in student.get("/topics/1").data
    assert b"Laws notes" in student.get("/search?q=newton").data
    assert b"Laws notes" in student.get("/student").data
    r = student.get("/download/1")
    assert r.status_code == 302
    loc = r.headers["Location"]
    print("Pre-signed URL:", loc[:110], "...")
    assert "test-bucket" in loc and "X-Amz-Signature" in loc and "attachment" in loc
    assert b"1</dd>" in teacher.get("/teacher").data     # download counter = 1

    # only owner may delete; student cannot
    assert post(student, "/teacher/materials/1/delete", {}).status_code == 403
    assert post(teacher, "/teacher/materials/1/delete", {}).status_code == 302
    assert "Contents" not in boto3.client("s3", region_name="ap-south-1").list_objects_v2(Bucket="test-bucket")

    # too-large upload
    app.config["MAX_CONTENT_LENGTH"] = 1000
    r = post(teacher, "/teacher/upload", {"title": "Big", "topic_id": "1",
                                          "file": (io.BytesIO(b"x" * 5000), "big.pdf")},
             content_type="multipart/form-data")
    assert r.status_code == 413 and b"too large" in r.data
    print("ALL TESTS PASSED")
