"""Cloudflare R2 (S3 compatible): hosts the finished MP4 at a public URL so Instagram can fetch it."""
from .util import env


def configured():
    """True only when every Cloudflare R2 value is set."""
    return all(env(k) for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_PUBLIC_URL"))


def _client():
    import boto3
    acct = env("R2_ACCOUNT_ID")
    if not (acct and env("R2_ACCESS_KEY_ID") and env("R2_SECRET_ACCESS_KEY") and env("R2_BUCKET") and env("R2_PUBLIC_URL")):
        raise RuntimeError("R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET, R2_PUBLIC_URL must be set")
    return boto3.client("s3", endpoint_url=f"https://{acct}.r2.cloudflarestorage.com",
                        aws_access_key_id=env("R2_ACCESS_KEY_ID"),
                        aws_secret_access_key=env("R2_SECRET_ACCESS_KEY"), region_name="auto")


def upload(path, key):
    _client().upload_file(str(path), env("R2_BUCKET"), key, ExtraArgs={"ContentType": "video/mp4"})
    return env("R2_PUBLIC_URL").rstrip("/") + "/" + key


def delete(key):
    try:
        _client().delete_object(Bucket=env("R2_BUCKET"), Key=key)
    except Exception:
        pass
