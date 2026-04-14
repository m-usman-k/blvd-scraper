# imgUpload.py
import boto3
from curl_cffi import requests
from urllib.parse import urlparse
import os
import time
from random import choice

# S3 setup — same env vars as cargurus_main.py (override on server)
AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY")
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")

s3_client = boto3.client(
    "s3",
    aws_access_key_id=AWS_ACCESS_KEY_ID,
    aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
    region_name=AWS_REGION,
)

bucket_name = os.environ.get("S3_BUCKET_NAME", "carzoomo-inventory")

# User agents for image requests
user_agents = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0',
]

PROXY_FILE = os.environ.get("VALID_PROXIES_FILE", os.path.join(os.path.dirname(__file__), "valid_proxies.txt"))


def load_proxies():
    if hasattr(load_proxies, "proxies"):
        return load_proxies.proxies

    proxies = []
    try:
        with open(PROXY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                line = line.replace("http://", "").replace("https://", "")
                proxies.append(line)
    except Exception:
        proxies = []

    load_proxies.proxies = proxies
    return proxies


def choose_proxy():
    proxies = load_proxies()
    if not proxies:
        return None
    proxy = choice(proxies)
    return {"http": f"http://{proxy}", "https": f"http://{proxy}"}


def process_image(image_data, vin=None, reporter=None):
    """Uploads images to S3 sequentially and returns the uploaded URLs."""
    if not image_data:
        return []

    results = []
    for i, item in enumerate(image_data):
        _, s3_url = upload_single_image(item, i, len(image_data), vin or "Unknown", reporter)
        if s3_url:
            results.append(s3_url)

    return results


def upload_single_image(item, i, total_count, vin, reporter):
    """Downloads one image and uploads it to S3."""
    try:
        if isinstance(item, str):
            url = item
        elif isinstance(item, dict):
            url = item.get('url') or item.get('thumbnailUrl')
            if not url:
                return i, None
        else:
            return i, None

        response = requests.get(url, impersonate="chrome120", timeout=30, proxies=choose_proxy())
        response.raise_for_status()
        content_type = response.headers.get('content-type', 'image/jpeg')

        filename = os.path.basename(urlparse(url).path)
        if not filename or '.' not in filename:
            filename = f"image_{int(time.time())}_{i}.jpg"

        s3_client.put_object(
            Bucket=bucket_name,
            Key=filename,
            Body=response.content,
            ContentType=content_type,
        )

        return i, f"https://{bucket_name}.s3.amazonaws.com/{filename}"
    except Exception:
        return i, None


def crash_img():
    pass


def recover_from_crash():
    pass


def scrape_and_save():
    pass


def del_data():
    pass


def merge_and_clear_crash_data():
    pass

