# BLVD Scraper

A Python scraper for BLVD wheelchair van dealer inventory.

## Overview

- Scrapes dealer inventory from BLVD using MongoDB leads.
- Loads dealer data from the `blvd.leads` collection.
- Fetches vehicle detail pages and images.
- Uploads images to S3 via `imgUpload.py`.

## Requirements

- Python 3.11 or newer
- MongoDB accessible at `mongodb://localhost:27017`
- AWS credentials configured in environment variables for S3 uploads
- Optional proxy configuration in `main.py`

## Installation

```bash
pip install -r requirements.txt
```

## Configuration

Set these environment variables before running:

- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`
- `AWS_REGION`
- `S3_BUCKET_NAME`

The script also reads dealer lead data from the `blvd.leads` collection.

## Usage

```bash
python main.py
```

## Project Files

- `main.py` — main BLVD scraper workflow
- `imgUpload.py` — image uploading and S3 helper
- `valid_proxies.txt` — proxy list used by the scraper
- `README.md` — project overview and usage
- `requirements.txt` — Python package dependencies
