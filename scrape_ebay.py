"""
eBay Product search scraper pipeline
Author: Senior Python Data Engineer
Date: June 23, 2026

Description:
A clean, modular, heavily commented procedural pipeline that scrapes search 
results from eBay, cleans up CSS layout differences, handles anti-bot measures 
with session-based cookies, and saves product attributes to a CSV.

Engineering Constraints Addressed:
1. Robust Headers: Realistic browser headers are supplied, including User-Agent,
   Accept-Language, Referer, and Sec-Fetch-* attributes.
2. Bot Bypass: Uses requests.Session() to query the eBay home page first, establishing
   cookies before running the search query, resolving 403 blocks.
3. DOM Parsing Strategy: Employs a dual-strategy selector targeting both traditional
   '.s-item' lists and modern '.s-card' card containers.
4. Clean Extraction: Decomposes nested screen-reader text ("Opens in a new window") 
   and status labels ("New Listing") to produce clean title fields.
5. Pricing Data: Strips currency tags and translates price values into clean floats.
6. Output: Saves cleaned listing dictionary records to 'ebay_iphone_pricing.csv' without index.
"""

import os
import re
import logging
import copy
from urllib.parse import quote_plus
import requests
from bs4 import BeautifulSoup
import pandas as pd

# Setup logger configuration for tracking execution steps
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)

# Configurable query parameters
SEARCH_QUERY = "iphone 13 refurbished"
OUTPUT_FILE = "ebay_iphone_pricing.csv"

# Request headers representing a real Chrome browser session
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "cross-site",
    "Sec-Fetch-User": "?1"
}


def create_ebay_session() -> requests.Session:
    """
    Step 1: Create a requests session and hit the home page first.
    This generates session cookies required by eBay's server to permit subsequent search calls.
    """
    logger.info("Step 1: Initializing request session to establish cookies...")
    session = requests.Session()
    
    try:
        # Hit home page with browser headers
        logger.info("Fetching eBay homepage to generate session tokens...")
        response = session.get("https://www.ebay.com/", headers=BROWSER_HEADERS, timeout=15)
        
        if response.status_code == 200:
            cookies_acquired = session.cookies.get_dict()
            logger.info(f"Successfully generated session. Acquired {len(cookies_acquired)} cookies.")
        else:
            logger.warning(f"Homepage returned unexpected status code: {response.status_code}. Proceeding anyway.")
            
        return session
        
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to initialize eBay session: {e}")
        raise


def fetch_search_results(session: requests.Session, query: str) -> str:
    """
    Step 2: Fetch the search results page HTML from eBay using the session.
    """
    # Build search query url
    encoded_query = quote_plus(query)
    search_url = f"https://www.ebay.com/sch/i.html?_nkw={encoded_query}"
    
    logger.info(f"Step 2: Requesting eBay search page for query '{query}'...")
    logger.info(f"Target URL: {search_url}")
    
    # Add home page as Referer to look like a natural transition click
    search_headers = {**BROWSER_HEADERS, "Referer": "https://www.ebay.com/"}
    
    try:
        response = session.get(search_url, headers=search_headers, timeout=15)
        
        # Verify response status is 200 OK
        if response.status_code != 200:
            raise requests.HTTPError(
                f"Failed to fetch search page. Server responded with status code: {response.status_code}"
            )
            
        logger.info(f"Search results received. Page HTML content length: {len(response.text)} bytes.")
        return response.text
        
    except requests.exceptions.RequestException as e:
        logger.error(f"Network error encountered during fetching: {e}")
        raise


def parse_listings_html(html_content: str) -> list:
    """
    Step 3: Parse the HTML source, locate product containers, and extract data fields.
    Handles both traditional list (.s-item) and card (.s-card) DOM designs.
    """
    logger.info("Step 3: Loading HTML into BeautifulSoup parser...")
    soup = BeautifulSoup(html_content, "html.parser")
    
    # Step 4: Scan and locate listing containers
    logger.info("Scanning for listing containers (.s-card or .s-item)...")
    containers = []
    
    # We loop through all elements and check if the exact class lists contain 's-card' or 's-item'
    for tag in soup.find_all(True):
        classes = tag.get("class", [])
        if "s-card" in classes or "s-item" in classes:
            containers.append(tag)
            
    total_containers = len(containers)
    logger.info(f"Located {total_containers} potential listing containers in DOM.")
    
    if total_containers == 0:
        logger.warning("No listing containers were matched. eBay layout might have changed or response was empty.")
        return []
        
    extracted_records = []
    
    logger.info("Step 5: Iterating through containers and extracting data fields...")
    for idx, c in enumerate(containers):
        try:
            # 1. Product URL
            # Look for standard link classes, falling back to the first anchor inside the card
            link_el = c.find(class_="s-item__link") or c.find(class_="s-card__link") or c.find("a")
            link = link_el.get("href", "").strip() if link_el else ""
            
            # Skip advertisement placeholders, mock link items, or items with no links
            if not link or "ebay.com/itm/123456" in link or "ebay.com/itm/12345" in link:
                continue

            # 2. Title (with deep cleaning)
            title_el = c.find(class_="s-item__title") or c.find(class_="s-card__title")
            if title_el:
                # Create a copy to decompose nested status spans without modifying the original DOM
                title_copy = copy.copy(title_el)
                
                # Decompose screen-reader tags (clipped class), "New Listing" flags, or "Opens in a new window" spans
                for child in title_copy.find_all(True):
                    text_val = child.get_text().lower()
                    classes = child.get("class", [])
                    if (
                        "clipped" in classes or 
                        "new listing" in text_val or 
                        "opens in" in text_val or 
                        "new window" in text_val
                    ):
                        child.decompose()
                        
                title = title_copy.get_text().strip()
            else:
                title = "N/A"
                
            # Skip promotional placeholder cards with blank titles or specific ad copy
            if title.lower() in ["shop on ebay", "n/a", ""]:
                continue
                
            # 3. Price (Cleaned to Float format)
            price_el = c.find(class_="s-item__price") or c.find(class_="s-card__price")
            price_raw = price_el.get_text().strip() if price_el else "N/A"
            price_val = price_raw
            
            if price_raw != "N/A":
                # Handle price ranges (e.g. "$239.99 to $259.99"). We extract the lower bound.
                if " to " in price_raw.lower():
                    price_val = price_raw.lower().split(" to ")[0]
                # Strip out non-numeric characters (except digits and decimal dots)
                price_val = re.sub(r'[^\d\.]', '', price_val)
                try:
                    price_val = float(price_val)
                except ValueError:
                    price_val = price_raw  # Keep raw text if conversion fails
                    
            # 4. Condition
            condition_el = (
                c.find(class_="s-item__subtitle") or 
                c.find(class_="secondaryInfo") or 
                c.find(class_="s-item__condition") or 
                c.find(class_="s-card__subtitle")
            )
            condition = condition_el.get_text().strip() if condition_el else "N/A"
            # Format condition dividers neatly
            condition = condition.replace("·", "-").strip()
            
            # 5. Shipping Cost (with Free shipping parsing)
            shipping_el = c.find(class_="s-item__shipping") or c.find(class_="s-item__logisticsCost")
            shipping_raw = "N/A"
            if shipping_el:
                shipping_raw = shipping_el.get_text().strip()
            else:
                # Fallback to search inside card attribute labels
                attr_rows = c.find_all(class_="s-card__attribute-row")
                for row in attr_rows:
                    text = row.get_text().strip()
                    if "delivery" in text.lower() or "shipping" in text.lower() or "free" in text.lower():
                        shipping_raw = text
                        break
            
            # Standardize Free shipping formats
            if "free" in shipping_raw.lower():
                shipping_cost = "Free shipping"
            elif shipping_raw != "N/A":
                # Strip out suffix strings like "delivery" or "estimated"
                shipping_cost = (
                    shipping_raw
                    .replace("delivery", "")
                    .replace("shipping", "")
                    .replace("estimated", "")
                    .strip()
                )
                # Clean extra multi-spaces
                shipping_cost = re.sub(r'\s+', ' ', shipping_cost)
            else:
                shipping_cost = "N/A"

            # Append the extracted product record
            extracted_records.append({
                "Title": title,
                "Price": price_val,
                "Condition": condition,
                "Shipping Cost": shipping_cost,
                "Product URL": link
            })
            
        except Exception as e:
            logger.warning(f"Error parsing item index {idx}: {e}. Skipping this item.")
            continue
            
    return extracted_records


def save_to_csv(data_list: list, filename: str):
    """
    Step 4: Load records into a pandas DataFrame and save to CSV.
    """
    logger.info(f"Step 6: Initializing pandas DataFrame with {len(data_list)} records...")
    df = pd.DataFrame(data_list)
    
    # Save file to disk without writing the index
    df.to_csv(filename, index=False, encoding="utf-8")
    logger.info(f"Successfully exported data to: {os.path.abspath(filename)}")


def main():
    logger.info("Starting the eBay Product Search Scraper Pipeline...")
    
    try:
        # Step A: Initialize Session and get Cookies
        session = create_ebay_session()
        
        # Step B: Request the search results page
        html_page = fetch_search_results(session, SEARCH_QUERY)
        
        # Step C: Parse listings out of the page
        listings = parse_listings_html(html_page)
        
        # Step D: Save data to CSV using pandas
        if listings:
            save_to_csv(listings, OUTPUT_FILE)
            logger.info("Pipeline executed successfully and all tasks are completed!")
        else:
            logger.error("No product listings were parsed. CSV output aborted.")
            
    except Exception as e:
        logger.critical(f"Pipeline crashed due to an unhandled exception: {e}", exc_info=True)


if __name__ == "__main__":
    main()
