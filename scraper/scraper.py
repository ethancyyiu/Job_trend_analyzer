from playwright.sync_api import sync_playwright
import psycopg2
from datetime import date
import time
import os
from dotenv import load_dotenv
import random
from analysis.date_parser import parse_date
import re
import logging
from analysis.salary_extractor import extract_salary
from analysis.skill_extractor import extract_skills, run
from analysis.job_details_extractor import extract_job_details, ensure_posting_detail_columns
from analysis.category_extractor import category_extractor 
from scraper.saving_forecast import generate_and_save_forecast
from scraper.record_time import record_successful_scrape

load_dotenv()
log = logging.getLogger(__name__)

DB_URL = os.environ["DATABASE_URL"]

def get_db():
    return psycopg2.connect(DB_URL)

def load_visible_jobs_for_one_minute(page):
    """Load LinkedIn's infinite-scroll search results before scanning cards."""
    end_time = time.time() + 10
    print("  Scrolling search results for 10 seconds...")

    while time.time() < end_time:
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1000)

def save(db, posting):
    try: 
        with db.cursor() as cur:
            cur.execute("""
                INSERT INTO postings (
                    title, company, location, description, date_scraped, date_posted,
                    salary_min, salary_max, salary_type, posting_url,
                    requirements, nice_to_haves, responsibilities
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (title, company, location)
                DO UPDATE SET
                    description = EXCLUDED.description,
                    salary_min = EXCLUDED.salary_min,
                    salary_max = EXCLUDED.salary_max,
                    salary_type = EXCLUDED.salary_type,
                    requirements = EXCLUDED.requirements,
                    nice_to_haves = EXCLUDED.nice_to_haves,
                    responsibilities = EXCLUDED.responsibilities,
                    date_scraped = EXCLUDED.date_scraped,
                    date_posted = EXCLUDED.date_posted,
                    posting_url = COALESCE(EXCLUDED.posting_url, postings.posting_url)
                RETURNING id;
            """, (
                posting['title'], posting['company'], posting['location'],
                posting['description'], date.today(), posting.get('date_posted'),
                posting.get('salary_min'), posting.get('salary_max'),
                posting.get('salary_type'), posting.get('posting_url'),
                posting.get('requirements', []), posting.get('nice_to_haves', []),
                posting.get('responsibilities')
            ))
        db.commit()
        print(f"  saved: {posting['title']} @ {posting['company']}\n")
        
    except Exception as e:
        db.rollback() 
        print("SQL error:", e)

def scrape(keyword, location, pages, batch_number):
    db = get_db()
    ensure_posting_detail_columns(db)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless = True)
        AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        context = browser.new_context(user_agent=AGENT)
        page = context.new_page()
        time.sleep(3)

        for page_num in range(pages):
            url = (
                f"https://www.linkedin.com/jobs/search/"
                f"?keywords={keyword}&location={location}&f_TPR=r604800&start={page_num * 25}"
            )
            print(f"\n--- Loading page {page_num + 1} ---")
            page.goto(url, timeout = 8000)
            page.wait_for_timeout(6000)
            
            # close login page 
            print("escaping from login")
            page.keyboard.press("Escape")
            page.wait_for_timeout(random.randint(7000, 10000))

            load_visible_jobs_for_one_minute(page)
            cards = page.query_selector_all("a.base-card__full-link")
            page.wait_for_timeout(random.randint(10000, 15000))
            print(f"  Found {len(cards)} job cards")

            for card in cards:
                try:
                    # The card itself contains the public, job-specific URL.
                    # Capture it before navigating into the detail panel.
                    posting_url = card.get_attribute("href")
                    try:
                        card.scroll_into_view_if_needed()
                        card.click(timeout=5000)
                    except Exception:
                        # use dom click to bypass the visual stuff
                        try:
                            card.evaluate("el => el.click()")
                        except Exception as e:
                            print("Card click failed, skipping ->", e)
                            continue

                    page.wait_for_timeout(4500)
                    
                    print("escaping from login")
                    page.keyboard.press("Escape")

                    title_el = page.query_selector("h2.top-card-layout__title")
                    company_el = page.query_selector(".topcard__org-name-link")
                    location_el = page.query_selector(".topcard__flavor--bullet")

                    title = title_el.inner_text().strip() if title_el else None
                    company = company_el.inner_text().strip() if company_el else None
                    location = location_el.inner_text().strip() if location_el else None
                    
                    
                    posted_el = page.query_selector(".jobs-unified-top-card__posted-date") \
                        or page.query_selector(".posted-time-ago__text")
                    posted_text = posted_el.inner_text().strip() if posted_el else ""
                    match = re.search(r'(\d+\s+(?:hour|minute|day|week|month|year)s?\s+ago)', posted_text.lower())
                    date_posted = parse_date(match.group(1)) if match else None
                    print(f"    date_posted: {date_posted} (raw: '{posted_text}')")
                    print(f"location: {location}")


                    desc_el = (
                        page.query_selector(".jobs-description__content .jobs-description-content__text") or
                        page.query_selector(".jobs-description__content") or
                        page.query_selector(".show-more-less-html__markup")
                    )
                    description = desc_el.inner_text().strip() if desc_el else ""
                    print(f"    description: {len(description)} chars")

                    if not title or not company:
                        print("    Missing title or company — skipping")
                        continue
                    
                    if description:
                            salary_min, salary_max, salary_type = extract_salary(description)
                    else :
                           salary_min, salary_max, salary_type = None, None, None
                           
                    print(f"min={salary_min}, max={salary_max}, type={salary_type}")
                    print(f"on page: {batch_number}")

                    details = extract_job_details(description)
                    save(db, {
                        "title":    title,
                        "company":  company,
                        "location": location,
                        "description": description,
                        "date_posted": date_posted,
                        "salary_min":  salary_min,
                        "salary_max":  salary_max,
                        "salary_type": salary_type,
                        "posting_url": posting_url,
                        "requirements": details["requirements"],
                        "nice_to_haves": details["nice_to_haves"],
                        "responsibilities": details["responsibilities"],
                    })

                except Exception as e:
                    print(f"    Error on card: {e}")
                    continue
            
            batch_number += 1
            time.sleep(random.uniform(2, 4))

        browser.close()
        db.close()
        print("\nScrape complete.")


if __name__ == "__main__":
    scrape("software engineer intern", "canada", 1, 1)
    scrape("software developer intern", "canada", 1, 2)
    scrape("software engineering co-op", "canada", 1, 3)
    scrape("data analyst intern", "canada", 1, 4)
    scrape("data analyst co-op", "canada", 1, 5)
    scrape("data science intern", "canada", 1, 6)
    scrape("data engineer intern", "canada", 1, 7)
    scrape("machine learning engineer intern", "canada", 1, 8)
    scrape("AI intern", "canada", 1, 9)
    #scrape("software developer co-op", "canada", 1, 4)
    # scrape("frontend developer intern", "canada", 1, 5)
    # scrape("backend developer intern", "canada", 1, 6)
    # scrape("full stack developer intern", "canada", 1, 7)

    run()
    category_extractor()
    generate_and_save_forecast()
    record_successful_scrape()
    # Warm persistent embeddings after a successful scrape, outside the user request.
    try:
        from fastapi import Response
        from api.job_graph import get_job_graph
        get_job_graph(Response(), 200)
    except Exception:
        log.exception("Job network prewarm failed; the API can rebuild it on demand")

    # Opt in only on a worker with persistent index storage and retrieval dependencies.
    if os.getenv("MARKET_PULSE_INDEX_DIR"):
        from retrieval.refresh_index import post_scrape_refresh
        result = post_scrape_refresh()
        log.info("Local retrieval index refreshed: %s", result["cache"])
