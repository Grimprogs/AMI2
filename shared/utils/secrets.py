import boto3
import json
import os
from functools import lru_cache


@lru_cache(maxsize=1)
def get_gemini_api_key() -> str:
    """
    Fetch Gemini API key from AWS Secrets Manager.
    Cached after first call so we don't hit Secrets Manager on every request.
    """
    # Allow override via env var for local testing
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"]

    client = boto3.client("secretsmanager", region_name="ap-south-1")
    response = client.get_secret_value(SecretId="survey-audit/gemini-api-key")
    secret = json.loads(response["SecretString"])
    return secret["GEMINI_API_KEY"]