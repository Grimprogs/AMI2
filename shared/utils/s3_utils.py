import boto3
import json
from typing import Any, Dict


s3 = boto3.client("s3", region_name="ap-south-1")


def download_audio(bucket: str, key: str, local_path: str) -> str:
    """Download audio file from S3 to local path. Returns local path."""
    s3.download_file(bucket, key, local_path)
    return local_path


def upload_json(bucket: str, key: str, data: Dict[str, Any]) -> None:
    """Upload a dict as JSON to S3."""
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=json.dumps(data, ensure_ascii=False, indent=2),
        ContentType="application/json"
    )


def download_json(bucket: str, key: str) -> Dict[str, Any]:
    """Download and parse a JSON file from S3."""
    response = s3.get_object(Bucket=bucket, Key=key)
    return json.loads(response["Body"].read().decode("utf-8"))


def list_objects(bucket: str, prefix: str) -> list:
    """List all objects in a bucket with given prefix."""
    response = s3.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return [obj["Key"] for obj in response.get("Contents", [])]