"""Extract the text of the requirements PDF for quick reference.

Run (Python with pdfplumber installed):
  python scripts/extract_pdf_text.py
Output:
  docs/requirements_extract.txt
"""

import io
import os
import sys

import pdfplumber

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PDF_PATH = os.path.join(REPO_ROOT, "docs", "AI_College_Timetable_Generation_Project_Requirements.pdf")
OUT_PATH = os.path.join(REPO_ROOT, "docs", "requirements_extract.txt")

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

with pdfplumber.open(PDF_PATH) as pdf:
    print("PAGES:", len(pdf.pages))
    for i, page in enumerate(pdf.pages):
        print(f"===== PAGE {i+1} =====")
        print(page.extract_text() or "[no text]")
