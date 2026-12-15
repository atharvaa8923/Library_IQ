"""Capture a screenshot of every LibraryIQ app page (used for the final report).

    pip install playwright && python -m playwright install chromium     # one-time
    streamlit run app/streamlit_app.py                                   # in another terminal
    python scripts/capture_screenshots.py                                # -> reports/screenshots/*.png

Options: --url (default http://localhost:8501), --out (default reports/screenshots),
--chromium PATH (use an existing Chromium), --banner TEXT (stamp a note on the AI pages).
The AI pages call the local Llama model, so start Ollama first for real answers.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

BANNER_JS = """t => { const d = document.createElement('div'); d.textContent = t;
  d.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#b45309;color:#fff;'
    + 'font:600 15px sans-serif;padding:8px 16px;text-align:center';
  document.body.appendChild(d); }"""


def tab(page, name: str):
    page.get_by_role("tab", name=name).click()
    page.wait_for_timeout(2500)


FULL_HEIGHT_JS = """() => { const m = document.querySelector('[data-testid="stMain"]') || document.querySelector('section.main');
  if (m) m.scrollTo(0, 0); window.scrollTo(0, 0);
  const inner = m && (m.querySelector('[data-testid="stMainBlockContainer"]') || m.firstElementChild);
  return Math.ceil((inner ? inner.scrollHeight : document.body.scrollHeight) + 120); }"""


def open_first_expander(page):
    page.locator('[data-testid="stExpander"] summary >> visible=true').first.click()
    page.wait_for_timeout(1500)


def shot(page, out: Path, name: str, banner: str | None = None):
    """Streamlit scrolls inside its own panel, so grow the viewport to the content height first."""
    height = min(max(page.evaluate(FULL_HEIGHT_JS), 900), 4000)
    page.set_viewport_size({"width": 1440, "height": height})
    page.wait_for_timeout(1500)
    page.evaluate(FULL_HEIGHT_JS)
    if banner:
        page.evaluate(BANNER_JS, banner)
        page.wait_for_timeout(500)
    page.screenshot(path=str(out / name))
    if banner:
        page.evaluate("() => document.body.lastChild.remove()")
    page.set_viewport_size({"width": 1440, "height": 900})
    print("saved", out / name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8501")
    ap.add_argument("--out", default=str(ROOT / "reports" / "screenshots"))
    ap.add_argument("--chromium")
    ap.add_argument("--banner")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=a.chromium) if a.chromium else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        page.goto(a.url)
        page.get_by_role("tab", name="Dashboard").wait_for(timeout=60000)
        page.wait_for_timeout(6000)

        shot(page, out, "01_dashboard.png")

        tab(page, "Ask the data")
        page.get_by_label("Your question").fill("Which branches had the highest overdue rate in 2026?")
        page.get_by_role("button", name="Ask", exact=True).click()
        page.get_by_text("How this was answered").first.wait_for(timeout=180000)
        page.get_by_text("How this was answered").first.click()
        page.wait_for_timeout(2000)
        shot(page, out, "02_ask_the_data.png", a.banner)

        tab(page, "Policy & feedback Q&A")
        page.get_by_label("Question", exact=True).fill("Are seniors charged overdue fines?")
        page.get_by_role("button", name="Search & answer").click()
        page.wait_for_timeout(1500)
        page.locator('[data-testid="stSpinner"]').wait_for(state="detached", timeout=180000)
        page.wait_for_timeout(2000)
        open_first_expander(page)
        shot(page, out, "03_policy_feedback_qa.png", a.banner)

        tab(page, "AI insights")
        page.get_by_role("button", name="Generate briefing").click()
        page.wait_for_timeout(1500)
        page.locator('[data-testid="stSpinner"]').wait_for(state="detached", timeout=300000)
        page.wait_for_timeout(2000)
        open_first_expander(page)
        shot(page, out, "04_ai_insights.png", a.banner)

        tab(page, "Member retention")
        page.wait_for_timeout(2000)
        shot(page, out, "05_member_retention.png")

        tab(page, "Data pipeline")
        shot(page, out, "06_data_pipeline.png")

        errors = page.locator('[data-testid="stException"]').count()
        print(f"Streamlit exceptions on page: {errors}")
        browser.close()


if __name__ == "__main__":
    main()
