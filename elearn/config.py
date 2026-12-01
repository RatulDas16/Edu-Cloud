"""Central configuration. Values come from environment variables (loaded from .env)."""
import os

from dotenv import load_dotenv

# Reads the .env file that sits next to this file and copies its lines into os.environ.
# boto3 automatically picks up AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY from os.environ.
load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _require(name):
    """Return an environment variable or stop with a clear message if it is missing."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing environment variable {name}. Check your .env file.")
    return value


class Config:
    SECRET_KEY = _require("SECRET_KEY")                      # signs the login session cookie
    S3_BUCKET = _require("S3_BUCKET")                        # bucket that stores study materials
    TEACHER_INVITE_CODE = _require("TEACHER_INVITE_CODE")    # needed to register as a teacher
    AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")  # Mumbai region

    DATABASE = os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "elearn.db"))

    MAX_CONTENT_LENGTH = 25 * 1024 * 1024    # reject any request bigger than 25 MB
    PRESIGNED_URL_EXPIRY = 300               # download links stay valid for 5 minutes
    ALLOWED_EXTENSIONS = {
        "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx",
        "txt", "csv", "zip", "png", "jpg", "jpeg", "mp4",
    }

    SESSION_COOKIE_HTTPONLY = True    # JavaScript cannot read the session cookie
    SESSION_COOKIE_SAMESITE = "Lax"   # cookie is not sent on cross-site POST requests
