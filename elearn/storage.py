"""All Amazon S3 operations live here, so the rest of the app never touches boto3."""
import uuid

import boto3
from botocore.config import Config as BotoConfig
from flask import current_app
from werkzeug.utils import secure_filename


def _client():
    # Region + Signature Version 4 are required for pre-signed URLs in newer regions
    # such as ap-south-1 (Mumbai). Credentials are read from environment variables.
    region = current_app.config["AWS_REGION"]
    return boto3.client(
        "s3",
        region_name=region,
        # Explicit regional endpoint: without it boto3 may sign links for the global
        # host, which fails (redirect/SignatureDoesNotMatch) for new non-us-east-1 buckets.
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=BotoConfig(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


def build_key(subject_id, topic_id, filename):
    """Create a unique S3 object key such as materials/2/5/9f1c...3a_notes.pdf"""
    return f"materials/{subject_id}/{topic_id}/{uuid.uuid4().hex}_{secure_filename(filename)}"


def upload_file(fileobj, key, content_type):
    _client().upload_fileobj(
        fileobj,
        current_app.config["S3_BUCKET"],
        key,
        ExtraArgs={"ContentType": content_type, "ServerSideEncryption": "AES256"},
    )


def delete_file(key):
    _client().delete_object(Bucket=current_app.config["S3_BUCKET"], Key=key)


def presigned_download_url(key, download_name):
    """Temporary link that lets the browser download a private object directly from S3."""
    return _client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": current_app.config["S3_BUCKET"],
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{download_name}"',
        },
        ExpiresIn=current_app.config["PRESIGNED_URL_EXPIRY"],
    )
