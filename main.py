import json
import os
import re
import time
import datetime
import requests
from random import choice
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from pymongo import MongoClient
from imgUpload import process_image, s3_client, bucket_name

# --- Configuration ---
BASE_URL = "https://www.blvd.com/ajax-vans.php"
OUTPUT_JSON = "output.json"
EXISTING_ID_FILE = "existing_id.txt"
CRASH_ID_FILE = "crash_id.txt"

PROXIES = {
    "http": "http://cyqdbrzl:vaxkcbmgkg3f@9.142.40.6:6676",
    "https": "http://cyqdbrzl:vaxkcbmgkg3f@9.142.40.6:6676"
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
    "Accept": "text/html, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.blvd.com/",
}

BASE_PAYLOAD = {
    "vehicle_sql": ["DealerID='sylacauga'", "available='available'"],
    "perpage": 16,
    "sortby": " ORDER BY hasphotos DESC, year DESC",
    "heading": "Sylacauga Handicapped Wheelchair Van Inventory",
}

# MongoDB setup
client = MongoClient(
    'mongodb://localhost:27017',
    serverSelectionTimeoutMS=5000
)
db = client['blvd']
collection = db['vehicles']
dealer_collection = db['dealers']
leads_collection = db['leads']

# ANSI Color Codes for logging
CLR_RESET = "\033[0m"
CLR_BOLD = "\033[1m"
CLR_BLUE = "\033[94m"
CLR_GREEN = "\033[92m"
CLR_CYAN = "\033[96m"
CLR_YELLOW = "\033[93m"
CLR_RED = "\033[91m"
CLR_MAGENTA = "\033[95m"

existing_id = set()
new_id = set()


def print_info(msg, indent=0):
    prefix = "  " * indent + "[INFO]"
    print(f"{CLR_CYAN}{prefix}{CLR_RESET} {msg}")


def print_success(msg, indent=0):
    prefix = "  " * indent + "[OK]"
    print(f"{CLR_GREEN}{prefix}{CLR_RESET} {msg}")


def print_warning(msg, indent=0):
    prefix = "  " * indent + "[WARN]"
    print(f"{CLR_YELLOW}{prefix}{CLR_RESET} {msg}")


def print_error(msg, indent=0):
    prefix = "  " * indent + "[ERROR]"
    print(f"{CLR_RED}{prefix}{CLR_RESET} {msg}")


def load_existing_ids():
    if not os.path.exists(EXISTING_ID_FILE):
        return set()
    with open(EXISTING_ID_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def save_existing_ids():
    with open(EXISTING_ID_FILE, "w", encoding="utf-8") as f:
        for item_id in sorted(existing_id):
            f.write(f"{item_id}\n")


def crash_data():
    with open(CRASH_ID_FILE, "w", encoding="utf-8") as f:
        for item_id in sorted(new_id):
            f.write(f"{item_id}\n")


def recover_from_crash():
    if not os.path.exists(CRASH_ID_FILE):
        return
    with open(CRASH_ID_FILE, "r", encoding="utf-8") as f:
        recovered_ids = {line.strip() for line in f if line.strip()}
    existing_id.update(recovered_ids)
    os.remove(CRASH_ID_FILE)


def setup_database_indexes():
    try:
        collection.create_index("id", unique=True)
    except Exception:
        pass

    try:
        dealer_collection.create_index("id", unique=True)
    except Exception:
        pass


def load_desired_dealers_from_mongo():
    dealers = []
    try:
        print_info("Fetching dealers from leads collection...")
        cursor = leads_collection.find({}, {
            "leadId": 1,
            "dealerId": 1,
            "dealerName": 1,
            "name": 1,
            "slug": 1,
            "public_url": 1,
            "publicUrl": 1,
            "dealer_url": 1,
            "dealerUrl": 1,
            "url": 1,
        })
        for doc in cursor:
            slug = str(doc.get("leadId") or doc.get("dealerId") or doc.get("slug") or doc.get("id") or "").strip()
            if not slug:
                continue
            name = doc.get("dealerName") or doc.get("name") or slug
            public_url = str(doc.get("public_url") or doc.get("publicUrl") or doc.get("dealer_url") or doc.get("dealerUrl") or doc.get("url") or "").strip()
            dealer_entry = {"id": slug, "name": name}
            if public_url:
                dealer_entry["public_url"] = public_url
            dealers.append(dealer_entry)
        print_success(f"Loaded {len(dealers)} dealers from MongoDB")
    except Exception as e:
        print_warning(f"Could not load leads from MongoDB: {e}")

    return dealers


def build_headers(referer=None):
    headers = HEADERS.copy()
    if referer:
        headers["Referer"] = referer
    return headers


def build_payload(dealer_slug, dealer_name, page):
    return {
        "vehicle_sql": [f"DealerID='{dealer_slug}'", "available='available'"],
        "perpage": 16,
        "sortby": " ORDER BY hasphotos DESC, year DESC",
        "heading": f"{dealer_name} Wheelchair Van Inventory",
        "page": page,
    }


def parse_vehicle_html(html_content):
    soup = BeautifulSoup(html_content, 'html.parser')
    vehicles = []
    items = soup.find_all('div', class_='track_vehicle')

    for item in items:
        try:
            v_id = item.get('data-id') or "N/A"
            title_tag = item.find('h3')
            title = title_tag.text.strip() if title_tag else "N/A"
            conv_tag = item.find('h4', class_='conversion')
            conversion = conv_tag.text.strip() if conv_tag else "N/A"
            miles = "N/A"
            price = "N/A"
            location = "N/A"

            vlistp_divs = item.find_all('div', class_='vlistp')
            for div in vlistp_divs:
                label = div.text.strip().lower()
                value_tag = div.find_next_sibling('h4')
                if not value_tag:
                    continue
                if 'miles' in label:
                    miles = value_tag.text.strip()
                elif 'price' in label:
                    price = value_tag.text.strip().replace(' ', '').replace('\n', '').replace('\r', '')
                elif 'dealernamevlistp' in div.get('class', []):
                    location = value_tag.text.strip()

            img_tag = item.find('img')
            img_url = img_tag.get('src') if img_tag else "N/A"
            if isinstance(img_url, str) and img_url.startswith('/'):
                img_url = "https://www.blvd.com" + img_url

            link_tag = item.find('a', href=re.compile(r'/wheelchair-vans/'))
            if not link_tag:
                link_tag = item.find('a', href=True)
            detail_url = link_tag.get('href') if link_tag else "N/A"
            if isinstance(detail_url, str) and detail_url.startswith('/'):
                detail_url = "https://www.blvd.com" + detail_url

            vehicles.append({
                "id": v_id,
                "title": title,
                "conversion": conversion,
                "miles": miles,
                "price": price,
                "location": location,
                "image_url": img_url,
                "details_url": detail_url,
            })
        except Exception as e:
            print_warning(f"Error parsing vehicle: {e}", indent=1)

    return vehicles


def normalize_currency(value):
    if not value or value == "N/A":
        return 0
    digits = re.sub(r'[^0-9]', '', value)
    return int(digits) if digits else 0


def normalize_miles(value):
    if not value or value == "N/A":
        return 0
    digits = re.sub(r'[^0-9]', '', value)
    return int(digits) if digits else 0


def fetch_detail_images(session, details_url):
    """Fetch the vehicle detail page and collect all image URLs."""
    if not details_url or details_url == "N/A":
        return []

    try:
        response = session.get(details_url, headers=HEADERS, proxies=choose_proxy(), timeout=15)
        if response.status_code != 200:
            return []

        soup = BeautifulSoup(response.text, 'html.parser')
        images = []

        for img in soup.find_all('img'):
            src = img.get('src') or img.get('data-src') or img.get('data-original')
            if not src:
                continue
            if src.startswith('//'):
                src = 'https:' + src
            elif src.startswith('/'):
                src = 'https://www.blvd.com' + src
            if re.search(r'\.(jpe?g|png|gif)(?:\?|$)', src, re.I):
                images.append(src)

        if not images:
            text = response.text
            pattern = r'"(https?://[^"\']+\.(?:jpe?g|png|gif)(?:\?[^"\']*)?)"'
            for match in re.findall(pattern, text, re.I):
                if 'blvd.com' in match and match not in images:
                    images.append(match)

        unique_images = []
        for image in images:
            if image not in unique_images:
                unique_images.append(image)

        return unique_images
    except Exception:
        return []


def normalize_detail_key(key):
    key = key.lower().strip()
    key = re.sub(r'[^a-z0-9]+', '_', key)
    key = key.strip('_')
    return {
        'year': 'year',
        'make': 'make',
        'model': 'model',
        'trim': 'trim',
        'vin': 'vin',
        'stock': 'stock',
        'stock_number': 'stock',
        'conversion': 'conversion',
        'miles': 'miles',
        'price': 'price',
        'color': 'color',
        'interior_color': 'interior_color',
        'engine': 'engine',
        'transmission': 'transmission',
        'fuel': 'fuel_type',
        'fuel_type': 'fuel_type',
        'body': 'body',
        'vehicle_condition': 'vehicle_condition',
        'dealer': 'dealer_name',
        'location': 'location',
    }.get(key, key)


def parse_detail_page(soup):
    detail_data = {}
    title_tag = soup.find('h1')
    if title_tag:
        detail_data['title'] = title_tag.text.strip()

    description_meta = soup.find('meta', attrs={'name': 'description'})
    if description_meta and description_meta.get('content'):
        detail_data['description'] = description_meta['content'].strip()

    table = soup.find('table', class_='table table-hover')
    if table:
        for tr in table.find_all('tr'):
            tds = [td.text.strip() for td in tr.find_all('td') if td.text.strip()]
            for i in range(0, len(tds) - 1, 2):
                raw_key = tds[i]
                raw_value = tds[i + 1]
                key = normalize_detail_key(raw_key)
                if key:
                    detail_data[key] = raw_value

    return detail_data


def parse_detail_images(html, soup):
    images = []

    # Collect only vehicle-specific gallery images from the detail page
    for img in soup.find_all('img'):
        src = img.get('src') or img.get('data-src') or img.get('data-original')
        if not src:
            continue
        if src.startswith('//'):
            src = 'https:' + src
        elif src.startswith('/'):
            src = 'https://www.blvd.com' + src
        if '/wheelchair-vans-dir/' in src and re.search(r'\.(?:jpe?g|jpeg|png|gif)(?:[\?"\'\s]|$)', src, re.I):
            images.append(src)

    # Also scan raw HTML only for vehicle gallery URLs under wheelchair-vans-dir
    for match in re.findall(r'(?:https?://www\.blvd\.com)?(/wheelchair-vans-dir/[^"\'\s]+\.(?:jpe?g|jpeg|png|gif))', html, re.I):
        src = match
        if src.startswith('//'):
            src = 'https:' + src
        elif src.startswith('/'):
            src = 'https://www.blvd.com' + src
        else:
            src = 'https://www.blvd.com/' + src.lstrip('/')
        images.append(src)

    unique_images = []
    for image in images:
        if image not in unique_images:
            unique_images.append(image)

    return unique_images


def parse_detail_dealer_info(soup, dealer_slug, dealer_name):
    dealer_data = {
        "id": dealer_slug,
        "dealer_type": "dealer",
        "name": dealer_name,
        "street": "N/A",
        "city": "N/A",
        "state": "N/A",
        "zip": "N/A",
        "country": "USA",
        "latitude": 0.0,
        "longitude": 0.0,
        "phone": "N/A",
        "website": "blvd.com",
        "url": f"https://www.blvd.com/wheelchair-van-dealers/{dealer_slug}",
        "source": "blvd",
        "about": "N/A",
        "updatedAt": datetime.datetime.utcnow(),
    }

    seller_block = soup.select_one('#stick-it-vfs .text-left')
    if seller_block:
        name_tag = seller_block.find('h3')
        if name_tag and name_tag.text.strip():
            dealer_data['name'] = name_tag.text.strip()

        address_tag = None
        for tag in seller_block.find_all('div', recursive=False):
            text = tag.get_text(separator=' ', strip=True)
            if text and ',' in text and any(ch.isdigit() for ch in text):
                address_tag = tag
                break

        if address_tag:
            lines = list(address_tag.stripped_strings)
            if len(lines) >= 2:
                dealer_data['street'] = lines[0]
                city_state_zip = lines[1]
            else:
                city_state_zip = address_tag.get_text(separator=' ', strip=True)

            match = re.search(r'^(?P<city>[^,]+),\s*(?P<state>[A-Z]{2})\s*(?P<zip>\d{5})$', city_state_zip)
            if match:
                dealer_data['city'] = match.group('city').strip()
                dealer_data['state'] = match.group('state').strip()
                dealer_data['zip'] = match.group('zip').strip()
            else:
                parts = [p.strip() for p in city_state_zip.split(',')]
                if len(parts) >= 2:
                    dealer_data['city'] = parts[0]
                    state_zip = parts[1].split()
                    if len(state_zip) >= 1:
                        dealer_data['state'] = state_zip[0]
                    if len(state_zip) >= 2:
                        dealer_data['zip'] = state_zip[1]

        phone_tag = seller_block.select_one('a[href^="tel:"]')
        if phone_tag:
            dealer_data['phone'] = phone_tag.get_text(strip=True)

        about_tag = seller_block.find('div', style=re.compile('margin-bottom: 5px|font-weight: bold', re.I))
        if about_tag and about_tag.text.strip():
            dealer_data['about'] = about_tag.text.strip()

    return dealer_data


def upsert_dealer_data(dealer_data):
    try:
        dealer_collection.update_one(
            {"id": dealer_data["id"]},
            {"$set": dealer_data},
            upsert=True,
        )
    except Exception as e:
        print_error(f"Mongo error saving dealer {dealer_data.get('id', 'N/A')}: {e}", indent=1)


def fetch_detail_page(session, details_url, dealer_slug, dealer_name):
    if not details_url or details_url == 'N/A':
        return {}, [], {}

    try:
        response = session.get(details_url, headers=HEADERS, proxies=choose_proxy(), timeout=15)
        if response.status_code != 200:
            return {}, [], {}

        soup = BeautifulSoup(response.text, 'html.parser')
        detail_data = parse_detail_page(soup)
        image_urls = parse_detail_images(response.text, soup)
        dealer_data = parse_detail_dealer_info(soup, dealer_slug, dealer_name)
        return detail_data, image_urls, dealer_data
    except Exception:
        return {}, [], {}


def create_vehicle_data(item, photo_links):
    return {
        "id": item.get("id", "N/A"),
        "listing_id": item.get("id", "N/A"),
        "title": item.get("title", "N/A"),
        "conversion": item.get("conversion", "N/A"),
        "year": item.get("year", "N/A"),
        "make": item.get("make", "N/A"),
        "model": item.get("model", "N/A"),
        "trim": item.get("trim", "N/A"),
        "vin": item.get("vin", "N/A"),
        "stock": item.get("stock", "N/A"),
        "price": normalize_currency(item.get("price", "N/A")),
        "miles": normalize_miles(item.get("miles", "N/A")),
        "location": item.get("location", "N/A"),
        "details_url": item.get("details_url", "N/A"),
        "dealer_id": item.get("dealer_id", ""),
        "dealer_name": item.get("dealer_name", ""),
        "source": "blvd",
        "image_url": item.get("image_url", "N/A"),
        "description": item.get("description", "N/A"),
        "color": item.get("color", "N/A"),
        "interior_color": item.get("interior_color", "N/A"),
        "engine": item.get("engine", "N/A"),
        "transmission": item.get("transmission", "N/A"),
        "fuel_type": item.get("fuel_type", "N/A"),
        "body": item.get("body", "N/A"),
        "media": {"photo_links": photo_links},
        "isDeleted": False,
        "isDeletedDate": None,
        "updatedAt": datetime.datetime.utcnow(),
    }


def insert_or_update_vehicle(vehicle_data, listing_id, new_flag, indent_level=0):
    try:
        action = "Creating" if new_flag else "Updating"
        print_info(f"Vehicle {listing_id}: {action} record")
        collection.update_one(
            {"id": vehicle_data["id"]},
            {"$set": vehicle_data},
            upsert=True,
        )
        print_success(f"Vehicle {listing_id}: Saved to MongoDB")
    except Exception as e:
        print_error(f"Mongo error saving vehicle {vehicle_data.get('id', 'N/A')}: {e}")


def insert_dealer_with_duplicate_handling(dealer_data):
    print_info(f"Upserting dealer: {CLR_BOLD}{dealer_data.get('name', 'N/A')}{CLR_RESET} ({dealer_data.get('id', 'N/A')})")
    try:
        dealer_collection.update_one(
            {"id": dealer_data["id"]},
            {"$set": dealer_data},
            upsert=True,
        )
        print_success(f"Dealer {dealer_data.get('id', 'N/A')}: Updated")
    except Exception as e:
        print_error(f"Mongo error saving dealer {dealer_data.get('id', 'N/A')}: {e}")


def mark_vehicles_as_deleted(dealer_id, current_ids):
    if not dealer_id:
        return

    query = {
        "dealer_id": dealer_id,
        "id": {"$nin": current_ids},
        "isDeleted": {"$ne": True},
    }
    result = collection.update_many(
        query,
        {"$set": {"isDeleted": True, "isDeletedDate": datetime.datetime.utcnow()}},
    )
    print_info(f"Vehicles marked as deleted: {result.modified_count}")


def cleanup_removed_dealers(active_dealer_ids):
    if not active_dealer_ids:
        removed_dealers = [doc["id"] for doc in dealer_collection.find({}, {"id": 1})]
        if not removed_dealers:
            print_info("No dealer records present; deleting all vehicles and clearing dealers.")
            delete_result = collection.delete_many({})
            print_info(f"Deleted {delete_result.deleted_count} vehicle(s)")
            dealer_delete_result = dealer_collection.delete_many({})
            print_info(f"Deleted {dealer_delete_result.deleted_count} dealer record(s)")
            return
    else:
        removed_dealers = [doc["id"] for doc in dealer_collection.find({"id": {"$nin": active_dealer_ids}}, {"id": 1})]

    if not removed_dealers:
        return

    print_info(f"Removing {len(removed_dealers)} dealer(s) no longer in leads collection")

    vehicles_to_remove = list(collection.find({"dealer_id": {"$in": removed_dealers}}, {"_id": 1, "media.photo_links": 1}))
    if vehicles_to_remove:
        vehicle_ids = [vehicle["_id"] for vehicle in vehicles_to_remove]
        photo_links = []
        for vehicle in vehicles_to_remove:
            photo_links.extend(vehicle.get("media", {}).get("photo_links", []) or [])

        unique_photo_links = list(dict.fromkeys(photo_links))
        for image_url in unique_photo_links:
            try:
                filename = os.path.basename(urlparse(image_url).path)
                if filename:
                    s3_client.delete_object(Bucket=bucket_name, Key=filename)
            except Exception:
                pass

        delete_result = collection.delete_many({"_id": {"$in": vehicle_ids}})
        print_info(f"Deleted {delete_result.deleted_count} vehicle(s) for removed dealer(s)")
    else:
        print_info("No vehicles found for removed dealer(s)")

    delete_result = dealer_collection.delete_many({"id": {"$in": removed_dealers}})
    print_info(f"Deleted {delete_result.deleted_count} removed dealer record(s)")


def del_data():
    print_info("CLEANUP OF DELETED VEHICLES")
    cutoff_date = datetime.datetime.utcnow() - datetime.timedelta(days=7)
    query = {
        "isDeleted": True,
        "isDeletedDate": {"$lt": cutoff_date},
    }
    vehicles_to_delete = list(collection.find(query))

    if not vehicles_to_delete:
        print_info("No vehicles to delete")
        return

    deleted_count = 0
    for vehicle in vehicles_to_delete:
        photo_links = vehicle.get("media", {}).get("photo_links", []) or []
        for image_url in photo_links:
            try:
                filename = os.path.basename(urlparse(image_url).path)
                if filename:
                    s3_client.delete_object(Bucket=bucket_name, Key=filename)
            except Exception:
                pass

        try:
            result = collection.delete_one({"_id": vehicle.get("_id")})
            if result.deleted_count > 0:
                deleted_count += 1
        except Exception as e:
            print_error(f"Error deleting vehicle {vehicle.get('id', 'N/A')}: {e}")

    print_success(f"Cleanup completed: {deleted_count} vehicles permanently deleted")


VALID_PROXIES_FILE = os.environ.get("VALID_PROXIES_FILE", os.path.join(os.path.dirname(__file__), "valid_proxies.txt"))


def load_proxy_list():
    if hasattr(load_proxy_list, "proxies"):
        return load_proxy_list.proxies

    proxies = []
    try:
        with open(VALID_PROXIES_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                line = line.replace("http://", "").replace("https://", "")
                proxies.append(line)
    except Exception:
        proxies = []

    load_proxy_list.proxies = proxies
    return proxies


def choose_proxy():
    proxies = load_proxy_list()
    if not proxies:
        return PROXIES
    proxy = choice(proxies)
    return {"http": f"http://{proxy}", "https": f"http://{proxy}"}


def scrape_inventory(session, dealer_slug, dealer_name):
    dealer_url = f"https://www.blvd.com/wheelchair-van-dealers/{dealer_slug}"
    print_info(f"Collecting session cookies for {CLR_BOLD}{dealer_name}{CLR_RESET} ({dealer_slug})...")
    try:
        session.get(dealer_url, headers=build_headers(dealer_url), proxies=choose_proxy(), timeout=15)
    except Exception as e:
        print_error(f"Failed to load dealer page: {e}")
        return [], 0

    all_vehicles = []
    current_page = 1

    print_info(f"Starting multi-page inventory scrape for {CLR_BOLD}{dealer_name}{CLR_RESET}...")
    while True:
        print_info(f"Scraping page {current_page}...")
        current_payload = build_payload(dealer_slug, dealer_name, current_page)

        try:
            response = session.post(
                BASE_URL,
                data={"obj": json.dumps(current_payload)},
                headers=build_headers(dealer_url),
                proxies=choose_proxy(),
                timeout=15,
            )
        except Exception as e:
            print_error(f"Error during page {current_page} scrape: {e}")
            break

        if response.status_code != 200:
            print_error(f"HTTP {response.status_code} on page {current_page}")
            break

        page_vehicles = parse_vehicle_html(response.text)
        if not page_vehicles:
            print_info(f"No vehicles found. Scrape complete.")
            break

        all_vehicles.extend(page_vehicles)
        print_success(f"Found {len(page_vehicles)} vehicles on this page. Total so far: {len(all_vehicles)}")

        if len(page_vehicles) < BASE_PAYLOAD["perpage"]:
            print_info(f"Last page detected")
            break

        current_page += 1
        time.sleep(1)

    return all_vehicles, current_page


def write_output_file(vehicles, pages_scanned):
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(
            {
                "status": "success",
                "total_items_found": len(vehicles),
                "total_pages_scanned": pages_scanned,
                "vehicles": vehicles,
            },
            f,
            indent=4,
            ensure_ascii=False,
        )


def main():
    global existing_id
    existing_id = load_existing_ids()
    recover_from_crash()
    setup_database_indexes()

    desired_dealers = load_desired_dealers_from_mongo()
    if not desired_dealers:
        print_warning("No dealers found in leads collection. Removing all stored dealers and vehicles.")
        cleanup_removed_dealers([])
        return

    active_dealer_ids = [dealer["id"] for dealer in desired_dealers]
    cleanup_removed_dealers(active_dealer_ids)

    session = requests.Session()
    all_vehicles = []
    total_pages_scanned = 0

    for dealer in desired_dealers:
        dealer_slug = dealer["id"]
        dealer_name = dealer["name"]

        dealer_page_url = dealer.get("public_url", "")
        if not dealer_page_url:
            dealer_page_url = f"https://www.blvd.com/wheelchair-van-dealers/{dealer_slug}"

        dealer_data = {
            "id": dealer_slug,
            "dealer_type": "dealer",
            "name": dealer_name,
            "street": "N/A",
            "city": "N/A",
            "state": "N/A",
            "zip": "N/A",
            "country": "USA",
            "latitude": 0.0,
            "longitude": 0.0,
            "phone": "N/A",
            "website": "blvd.com",
            "page_url": dealer_page_url,
            "url": dealer_page_url,
            "public_url": dealer.get("public_url", ""),
            "source": "blvd",
            "about": "N/A",
            "updatedAt": datetime.datetime.utcnow(),
        }
        insert_dealer_with_duplicate_handling(dealer_data)

        dealer_vehicles, pages_scanned = scrape_inventory(session, dealer_slug, dealer_name)
        total_pages_scanned += pages_scanned

        current_ids = []
        for item in dealer_vehicles:
            listing_id = str(item.get("id", "N/A"))
            if listing_id == "N/A":
                continue

            current_ids.append(listing_id)
            is_new = listing_id not in existing_id
            if is_new:
                new_id.add(listing_id)
                existing_id.add(listing_id)

            existing_doc = collection.find_one({"id": listing_id})

            detail_data = {}
            image_urls = []
            dealer_detail_data = {}
            details_url = item.get("details_url")
            if details_url and details_url != "N/A":
                detail_data, image_urls, dealer_detail_data = fetch_detail_page(session, details_url, dealer_slug, dealer_name)
                if dealer_detail_data:
                    upsert_dealer_data(dealer_detail_data)

            if not image_urls:
                image_url = item.get("image_url")
                if image_url and image_url != "N/A":
                    image_urls = [image_url]

            if not image_urls and existing_doc and existing_doc.get("media", {}).get("photo_links"):
                photo_links = existing_doc["media"]["photo_links"]
            else:
                photo_links = process_image(image_urls, vin=listing_id) if image_urls else []

            merged_item = {**item, **detail_data}
            merged_item["dealer_id"] = dealer_slug
            merged_item["dealer_name"] = dealer_name
            vehicle_data = create_vehicle_data(merged_item, photo_links)
            insert_or_update_vehicle(vehicle_data, listing_id, is_new, indent_level=0)
            all_vehicles.append(merged_item)
            print_success(f"Listing {listing_id}: Processing complete", indent=0)

        mark_vehicles_as_deleted(dealer_slug, current_ids)

    save_existing_ids()
    crash_data()
    write_output_file(all_vehicles, total_pages_scanned)
    del_data()

    if os.path.exists(CRASH_ID_FILE):
        os.remove(CRASH_ID_FILE)

    print_success(f"Script completed! Saved {len(all_vehicles)} vehicles", indent=0)


if __name__ == "__main__":
    main()
