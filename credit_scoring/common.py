import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlparse

FEATURES = ["LIMIT_BAL", "SEX", "EDUCATION", "MARRIAGE", "AGE", "PAY_0"] + [
    f"PAY_{i}" for i in range(2, 7)
] + [f"BILL_AMT{i}" for i in range(1, 7)] + [f"PAY_AMT{i}" for i in range(1, 7)]
TARGET = "target"


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Storage:
    def __init__(self, uri):
        self.client = None
        if uri.startswith("s3://"):
            import boto3
            parsed = urlparse(uri)
            self.bucket = parsed.netloc
            self.prefix = parsed.path.strip("/")
            self.client = boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT_URL", "https://storage.yandexcloud.net"),
                                       region_name=os.getenv("AWS_DEFAULT_REGION", "ru-central1"))
        else:
            self.root = Path(uri)

    def _key(self, name):
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Invalid storage key")
        return "/".join(filter(None, [getattr(self, "prefix", ""), name]))

    def get(self, name):
        key = self._key(name)
        if self.client:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return (self.root / key).read_bytes()

    def put(self, name, data):
        key = self._key(name)
        if self.client:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data)
        else:
            path = self.root / key
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_bytes(data)
            temporary.replace(path)

    def get_json(self, name):
        return json.loads(self.get(name))

    def put_json(self, name, value):
        self.put(name, json.dumps(value, indent=2, allow_nan=False).encode())
