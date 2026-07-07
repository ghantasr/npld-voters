#!/usr/bin/env python3
"""
Voter PDF Extractor - Extracts voter data from NLPD PDFs using OCR
and exports to CSV + creates a searchable HTML interface.

Features:
- Telugu OCR with Tesseract
- English-to-Telugu transliteration search
- Mobile-friendly responsive web app
- CSV/JSON export
- Scalable - handles 100+ PDFs

Usage:
    python3 extract_voters.py                    # Process all PDFs in current directory
    python3 extract_voters.py --pdfs file1.pdf file2.pdf  # Process specific PDFs
    python3 extract_voters.py --no-web           # Only generate CSV, skip web app
"""

import os
import sys
import re
import csv
import json
import glob
import argparse
import subprocess
import tempfile
from pathlib import Path

try:
    import fitz
except ImportError:
    print("Installing PyMuPDF...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "PyMuPDF", "--break-system-packages"])
    import fitz

try:
    from indic_transliteration import sanscript
    HAS_INDIC = True
except ImportError:
    print("Installing indic-transliteration for better Telugu→English search...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "indic-transliteration", "--break-system-packages"])
    from indic_transliteration import sanscript
    HAS_INDIC = True


def telugu_to_english(text):
    """Convert Telugu text to English using proper transliteration library.
    Returns both the standard transliteration and common spelling variants
    so that searches like 'reddy', 'krishna', 'venkata' all work."""
    if not text or not HAS_INDIC:
        return text.lower() if text else ""
    try:
        result = sanscript.transliterate(text, sanscript.TELUGU, sanscript.HK)
        # Make it search-friendly: lowercase, normalize special chars
        result = result.lower()
        result = result.replace('è', 'e')  # vowel sign e
        result = result.replace('é', 'e')
        result = result.replace('z', 'sh')  # శ -> sh
        result = result.replace('S', 'sh')  # ష -> sh
        result = result.replace('N', 'n')   # ణ -> n
        result = result.replace('M', 'm')   # అం -> m
        result = result.replace('R', 'r')   # ఋ -> r
        result = result.replace('D', 'd')   # డ -> d
        result = result.replace('~', '')    # remove tildes
        result = result.replace("'", '')    # remove apostrophes
        # Also generate common English spelling variants for better search
        # e.g., "reddi" should also match "reddy", "krishna" should match "krsna"
        variants = []
        # డ్డి -> ddi/ddy (e.g., రెడ్డి -> reddi/reddy)
        if 'ddi' in result:
            variants.append(result.replace('ddi', 'ddy'))
        # కృష్ణ -> krsna/krishna
        if 'krsna' in result:
            variants.append(result.replace('krsna', 'krishna'))
        if 'krshna' in result:
            variants.append(result.replace('krshna', 'krishna'))
        # వెంకట -> vemkata/venkata
        if 'vemkata' in result:
            variants.append(result.replace('vemkata', 'venkata'))
        if 'vemka' in result:
            variants.append(result.replace('vemka', 'venka'))
        # శ్రీ -> shri/sri
        if 'shri' in result:
            variants.append(result.replace('shri', 'sri'))
        # నాయుడు -> nayudu/naidu
        if 'nayudu' in result:
            variants.append(result.replace('nayudu', 'naidu'))
        # రావు -> ravu/rao
        if 'ravu' in result:
            variants.append(result.replace('ravu', 'rao'))
        # లక్ష్మి -> laksmi/lakshmi
        if 'laksmi' in result:
            variants.append(result.replace('laksmi', 'lakshmi'))
        if 'lakshmi' in result:
            variants.append(result.replace('lakshmi', 'laksmi'))
        # చ -> ca/cha (e.g., చల్లా -> calla/challa)
        if 'ca' in result:
            variants.append(result.replace('ca', 'cha'))
        if 'cu' in result:
            variants.append(result.replace('cu', 'chu'))
        if 'co' in result:
            variants.append(result.replace('co', 'cho'))
        # క్ష -> ksha/ksha
        if 'ksh' in result:
            variants.append(result.replace('ksh', 'x'))  # some spellings
        # Combine original + variants for maximum searchability
        all_forms = [result] + variants
        return ' '.join(all_forms)
    except:
        return text.lower()


def extract_text_from_pdf_page(pdf_path, page_num, dpi=300):
    """Extract text from a PDF page using OCR."""
    try:
        doc = fitz.open(pdf_path)
        if page_num >= len(doc):
            doc.close()
            return ""
        page = doc[page_num]
        pix = page.get_pixmap(dpi=dpi)
        doc.close()
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            tmp_path = tmp.name
            pix.save(tmp_path)
        try:
            result = subprocess.run(
                ['tesseract', tmp_path, 'stdout', '-l', 'tel+eng', '--psm', '4'],
                capture_output=True, text=True, timeout=60
            )
            text = result.stdout
        except Exception as e:
            print(f"  OCR error: {e}")
            text = ""
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        return text
    except Exception as e:
        print(f"  Error processing page {page_num}: {e}")
        return ""


def parse_voter_data(ocr_text, part_number=""):
    """Parse OCR text to extract voter records."""
    voters = []
    lines = ocr_text.split('\n')
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if any(skip in line for skip in ['వరుస', 'ఇంటి నం', 'ఓటరు పేరు', 'బంధుత్వం',
                                          'వయసు', 'పురుష', 'సంఖ్య', 'పుట సంఖ్య',
                                          'శాసనసభ', 'నియోజకవర్గం', 'గడి సంఖ్య',
                                          'వైబేధం', 'వైటేధం', 'స్రీ', 'కార్డు']):
            continue
        if len(line) < 5:
            continue
        epic_match = re.search(r'(AP\d{12})', line)
        age_match = re.search(r'\b(\d{2,3})\b', line)
        if not (epic_match or age_match):
            continue
        parts = re.split(r'\s{2,}', line)
        if len(parts) < 4:
            parts = line.split()
        if len(parts) >= 4:
            record = {
                'varusa_sankya': '', 'house_number': '', 'voter_name': '',
                'relation_type': '', 'relation_name': '', 'age': '',
                'gender': '', 'epic_id': '', 'part_number': part_number
            }
            if epic_match:
                record['epic_id'] = epic_match.group(1)
                line_without_epic = line.replace(record['epic_id'], '').strip()
                parts = re.split(r'\s{2,}', line_without_epic)
                if len(parts) < 4:
                    parts = line_without_epic.split()
            if age_match:
                age_val = age_match.group(1)
                age_num = int(age_val)
                if 18 <= age_num <= 120:
                    record['age'] = age_val
            if parts and parts[0].strip().isdigit():
                record['varusa_sankya'] = parts[0].strip()
                parts = parts[1:]
            house_pattern = r'^[\d]+[-/][\d]+[-/\w]*$'
            if parts and re.match(house_pattern, parts[0].strip()):
                record['house_number'] = parts[0].strip()
                parts = parts[1:]
            name_parts = []
            rel_name_parts = []
            in_relation = False
            for part in parts:
                part_stripped = part.strip()
                if not part_stripped:
                    continue
                if part_stripped in ['తం', 'త', 'భ'] or part_stripped in ['" "', '""', '"']:
                    record['relation_type'] = part_stripped
                    in_relation = True
                    continue
                if part_stripped in ['పు', 'స్త్రీ']:
                    record['gender'] = 'పు' if part_stripped == 'పు' else 'స్త్రీ'
                    continue
                if part_stripped.isdigit() and 18 <= int(part_stripped) <= 120:
                    record['age'] = part_stripped
                    continue
                if in_relation:
                    rel_name_parts.append(part_stripped)
                else:
                    name_parts.append(part_stripped)
            if name_parts:
                record['voter_name'] = ' '.join(name_parts)
            if rel_name_parts:
                record['relation_name'] = ' '.join(rel_name_parts)
            if record['voter_name'] or record['epic_id']:
                voters.append(record)
    return voters


def extract_pdf_info(pdf_path):
    """Extract metadata from PDF filename."""
    filename = os.path.basename(pdf_path)
    match = re.match(r'S(\d+)_(\d+)_(\d+)\.pdf', filename)
    part_number = ""
    constituency = ""
    if match:
        part_number = match.group(3)
        constituency = match.group(2)
    return {'filename': filename, 'part_number': part_number, 'constituency': constituency, 'path': pdf_path}


def process_pdf(pdf_path, dpi=300):
    """Process a single PDF and extract all voter data."""
    print(f"\nProcessing: {os.path.basename(pdf_path)}")
    info = extract_pdf_info(pdf_path)
    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    doc.close()
    all_voters = []
    for page_num in range(total_pages):
        if page_num == 0:
            continue
        print(f"  OCR page {page_num + 1}/{total_pages}...", end=" ", flush=True)
        text = extract_text_from_pdf_page(pdf_path, page_num, dpi)
        if text.strip():
            voters = parse_voter_data(text, info['part_number'])
            if voters:
                print(f"-> {len(voters)} records found")
                all_voters.extend(voters)
            else:
                print("-> No records parsed")
        else:
            print("-> Empty OCR result")
    return all_voters, info


def save_to_csv(voters, output_path):
    """Save voter data to CSV file."""
    if not voters:
        print("No data to save!")
        return
    fieldnames = ['id', 'varusa_sankya', 'house_number', 'voter_name', 'voter_name_en',
                  'relation_type', 'relation_name', 'relation_name_en', 'age', 'gender',
                  'epic_id', 'part_number']
    with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(voters)
    print(f"\n✅ Saved {len(voters)} records to {output_path}")


def save_to_json(voters, output_path):
    """Save voter data to JSON file."""
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(voters, f, ensure_ascii=False, indent=2)
    print(f"✅ Saved {len(voters)} records to {output_path}")


def create_web_app(voters, output_dir):
    """Create a searchable HTML web interface for voter data."""
    voters_json = json.dumps(voters, ensure_ascii=False)
    part_numbers = sorted(set(v['part_number'] for v in voters if v['part_number']))
    part_options = ''.join(f'<option value="{p}">Part {p}</option>' for p in part_numbers)

    html_content = f'''<!DOCTYPE html>
<html lang="te">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>వోటర్ల వివరాలు - Voter Search</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Noto Sans Telugu',sans-serif; background:#f0f2f5; color:#333; min-height:100vh; -webkit-text-size-adjust:100%; }}
.header {{ background:linear-gradient(135deg,#1a73e8,#0d47a1); color:white; padding:14px 16px; box-shadow:0 2px 8px rgba(0,0,0,0.2); position:sticky; top:0; z-index:100; }}
.header h1 {{ font-size:19px; margin-bottom:2px; }}
.header p {{ font-size:13px; opacity:0.9; }}
.container {{ max-width:1400px; margin:0 auto; padding:10px; }}
.search-section {{ background:white; border-radius:12px; padding:14px; margin-bottom:12px; box-shadow:0 1px 4px rgba(0,0,0,0.1); }}
.search-row {{ display:flex; gap:8px; flex-wrap:wrap; }}
.search-group {{ flex:1; min-width:140px; }}
.search-group label {{ display:block; font-size:11px; font-weight:600; color:#666; margin-bottom:3px; text-transform:uppercase; letter-spacing:0.5px; }}
.search-group input, .search-group select {{ width:100%; padding:10px 12px; border:2px solid #e0e0e0; border-radius:8px; font-size:15px; transition:border-color 0.2s; background:#fafafa; -webkit-appearance:none; }}
.search-group input:focus, .search-group select:focus {{ outline:none; border-color:#1a73e8; background:white; }}
.search-hint {{ font-size:11px; color:#999; margin-top:2px; }}
.stats-bar {{ display:flex; gap:10px; flex-wrap:wrap; padding:10px 0 4px 0; font-size:13px; color:#666; }}
.stats-bar span {{ background:#e8f0fe; padding:3px 10px; border-radius:16px; color:#1a73e8; font-weight:500; font-size:12px; }}
.table-container {{ background:white; border-radius:12px; overflow:hidden; box-shadow:0 1px 4px rgba(0,0,0,0.1); }}
.table-wrapper {{ overflow-x:auto; -webkit-overflow-scrolling:touch; }}
table {{ width:100%; border-collapse:collapse; font-size:13px; min-width:700px; }}
thead {{ background:#f8f9fa; }}
th {{ padding:10px 8px; text-align:left; font-weight:600; color:#555; border-bottom:2px solid #e0e0e0; white-space:nowrap; cursor:pointer; user-select:none; font-size:12px; position:sticky; top:0; background:#f8f9fa; z-index:2; }}
th:hover {{ background:#e8f0fe; }}
th .sort-icon {{ font-size:9px; margin-left:3px; opacity:0.5; }}
td {{ padding:8px; border-bottom:1px solid #f0f0f0; vertical-align:top; }}
tr:hover {{ background:#f5f8ff; }}
tr:active {{ background:#e8f0fe; }}
.voter-name {{ font-weight:500; color:#1a73e8; }}
.relation-name {{ color:#555; }}
.epic-id {{ font-family:'Courier New',monospace; font-size:12px; color:#2e7d32; font-weight:500; word-break:break-all; }}
.age-badge {{ display:inline-block; padding:2px 8px; border-radius:10px; font-weight:600; font-size:12px; }}
.age-young {{ background:#e8f5e9; color:#2e7d32; }}
.age-mid {{ background:#fff3e0; color:#e65100; }}
.age-senior {{ background:#fce4ec; color:#c62828; }}
.no-results {{ text-align:center; padding:40px 16px; color:#999; }}
.no-results h3 {{ font-size:16px; margin-bottom:6px; }}
.pagination {{ display:flex; justify-content:center; align-items:center; gap:6px; padding:12px; flex-wrap:wrap; }}
.pagination button {{ padding:8px 12px; border:1px solid #ddd; background:white; border-radius:6px; cursor:pointer; font-size:13px; min-width:36px; text-align:center; }}
.pagination button:hover:not(:disabled) {{ background:#e8f0fe; border-color:#1a73e8; }}
.pagination button:disabled {{ opacity:0.4; cursor:default; }}
.pagination button.active {{ background:#1a73e8; color:white; border-color:#1a73e8; }}
.pagination .page-info {{ padding:0 8px; color:#666; font-size:12px; }}
.actions {{ display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }}
.actions button {{ padding:10px 16px; border:none; border-radius:8px; cursor:pointer; font-size:13px; font-weight:500; flex:1; min-width:80px; }}
.btn-clear {{ background:#f5f5f5; color:#666; border:1px solid #ddd !important; }}
.btn-clear:active {{ background:#eee; }}
.btn-export {{ background:#2e7d32; color:white; }}
.btn-export:active {{ background:#1b5e20; }}
.telugu {{ font-family:'Noto Sans Telugu','Gautami','Nirmala UI','Segoe UI',sans-serif; }}
.footer {{ text-align:center; padding:16px; color:#999; font-size:12px; }}
@media (max-width:600px) {{
.header {{ padding:12px 12px; }}
.header h1 {{ font-size:17px; }}
.header p {{ font-size:12px; }}
.container {{ padding:8px; }}
.search-section {{ padding:10px; }}
.search-group {{ min-width:100%; }}
.search-group label {{ font-size:10px; }}
.search-group input, .search-group select {{ padding:12px 10px; font-size:16px; }}
table {{ font-size:12px; min-width:600px; }}
th, td {{ padding:6px 5px; }}
th {{ font-size:11px; }}
.epic-id {{ font-size:11px; }}
.actions button {{ padding:12px 12px; font-size:14px; }}
.pagination button {{ padding:10px 10px; min-width:40px; font-size:14px; }}
}}
@media (hover:none) and (pointer:coarse) {{
td, th {{ padding:10px 8px; }}
.pagination button {{ padding:10px 14px; }}
.actions button {{ padding:14px 16px; }}
}}
</style>
</head>
<body>
<div class="header">
<h1>🗳️ వోటర్ల వివరాలు</h1>
<p>మొత్తం వోటర్లు: <span id="totalCount">{len(voters)}</span> | <span id="partInfo">{len(part_numbers)} భాగాలు</span></p>
</div>
<div class="container">
<div class="search-section">
<div class="search-row">
<div class="search-group">
<label>🔍 పేరు / Name</label>
<input type="text" id="searchName" placeholder="తెలుగు లేదా ఆంగ్లంలో వెతకండి..." autocomplete="off" oninput="filterVoters()">
<div class="search-hint">💡 తెలుగు లేదా ఆంగ్లంలో టైప్ చేయండి (Type in Telugu or English)</div>
</div>
<div class="search-group" style="flex:0.7">
<label>🏠 ఇంటి నం.</label>
<input type="text" id="searchHouse" placeholder="ఇంటి నంబర్" autocomplete="off" oninput="filterVoters()">
</div>
<div class="search-group" style="flex:0.7">
<label>🆔 EPIC ID</label>
<input type="text" id="searchEpic" placeholder="EPIC కార్డు నంబర్" autocomplete="off" oninput="filterVoters()">
</div>
</div>
<div class="search-row" style="margin-top:6px">
<div class="search-group" style="flex:0.5;min-width:80px">
<label>📅 వయసు</label>
<input type="number" id="searchAge" placeholder="వయసు" min="18" max="120" oninput="filterVoters()">
</div>
<div class="search-group" style="flex:0.5;min-width:80px">
<label>📂 భాగం</label>
<select id="searchPart" onchange="filterVoters()">
<option value="">అన్నీ</option>
{part_options}
</select>
</div>
<div class="actions" style="flex:1;min-width:160px;margin-top:0;align-self:flex-end">
<button class="btn-clear" onclick="clearFilters()">✕ క్లియర్</button>
<button class="btn-export" onclick="exportCSV()">📥 CSV</button>
</div>
</div>
<div class="stats-bar">
<span id="resultCount">{len(voters)}</span> ఫలితాలు
</div>
</div>
<div class="table-container">
<div class="table-wrapper">
<table>
<thead>
<tr>
<th onclick="sortTable('varusa_sankya')"># వరుస సంఖ్య <span class="sort-icon">↕</span></th>
<th onclick="sortTable('house_number')">🏠 ఇంటి నం. <span class="sort-icon">↕</span></th>
<th onclick="sortTable('voter_name')">👤 ఓటరు పేరు <span class="sort-icon">↕</span></th>
<th onclick="sortTable('relation_type')">👪 బంధుత్వం <span class="sort-icon">↕</span></th>
<th onclick="sortTable('relation_name')">బంధుత్వం పేరు <span class="sort-icon">↕</span></th>
<th onclick="sortTable('age')">📅 వయసు <span class="sort-icon">↕</span></th>
<th onclick="sortTable('gender')">⚧ లింగం <span class="sort-icon">↕</span></th>
<th onclick="sortTable('epic_id')">🆔 EPIC ID <span class="sort-icon">↕</span></th>
<th onclick="sortTable('part_number')">📂 భాగం <span class="sort-icon">↕</span></th>
</tr>
</thead>
<tbody id="voterTableBody"></tbody>
</table>
</div>
<div class="pagination" id="pagination"></div>
</div>
</div>
<div class="footer">NLPD 2002 Voter Lists | Voter PDF Extractor</div>
<script>
const allVoters = {voters_json};
let filteredVoters = [...allVoters];
let currentPage = 1;
const pageSize = 50;
let sortField = null;
let sortAsc = true;

function matchesSearch(text, textEn, query) {{
if (!query) return true;
if (!text && !textEn) return false;
const lowerQuery = query.toLowerCase();
// Search in original Telugu text
if (text && text.toLowerCase().includes(lowerQuery)) return true;
// Search in pre-computed English transliteration
if (textEn && textEn.includes(lowerQuery)) return true;
return false;
}}

function getAgeClass(age) {{
const a = parseInt(age);
if (a < 35) return 'age-young';
if (a < 60) return 'age-mid';
return 'age-senior';
}}

function getRelationLabel(rel) {{
const map = {{'తం':'తండ్రి','త':'తల్లి','భ':'భర్త','" "':'ఇతరులు','""':'ఇతరులు'}};
return map[rel] || rel || '-';
}}

function getGenderLabel(g) {{
return g === 'పు' ? 'పురుషుడు' : g === 'స్త్రీ' ? 'స్త్రీ' : g || '-';
}}

function filterVoters() {{
const nameQ = document.getElementById('searchName').value.trim();
const houseQ = document.getElementById('searchHouse').value.trim().toLowerCase();
const epicQ = document.getElementById('searchEpic').value.trim().toLowerCase();
const ageQ = document.getElementById('searchAge').value.trim();
const partQ = document.getElementById('searchPart').value;
filteredVoters = allVoters.filter(v => {{
if (nameQ) {{
const nameMatch = matchesSearch(v.voter_name, v.voter_name_en, nameQ) || matchesSearch(v.relation_name, v.relation_name_en, nameQ);
if (!nameMatch) return false;
}}
if (houseQ && !v.house_number.toLowerCase().includes(houseQ)) return false;
if (epicQ && !v.epic_id.toLowerCase().includes(epicQ)) return false;
if (ageQ && v.age !== ageQ) return false;
if (partQ && v.part_number !== partQ) return false;
return true;
}});
if (sortField) sortTable(sortField, true);
currentPage = 1;
renderTable();
}}

function clearFilters() {{
document.getElementById('searchName').value = '';
document.getElementById('searchHouse').value = '';
document.getElementById('searchEpic').value = '';
document.getElementById('searchAge').value = '';
document.getElementById('searchPart').value = '';
filterVoters();
}}

function sortTable(field, skipToggle) {{
if (!skipToggle) {{
if (sortField === field) {{ sortAsc = !sortAsc; }}
else {{ sortField = field; sortAsc = true; }}
}}
filteredVoters.sort((a, b) => {{
let va = (a[field] || '').toString().toLowerCase();
let vb = (b[field] || '').toString().toLowerCase();
if (field === 'age' || field === 'id' || field === 'varusa_sankya') {{
va = parseInt(va) || 0;
vb = parseInt(vb) || 0;
}}
if (va < vb) return sortAsc ? -1 : 1;
if (va > vb) return sortAsc ? 1 : -1;
return 0;
}});
renderTable();
}}

function renderTable() {{
const tbody = document.getElementById('voterTableBody');
const total = filteredVoters.length;
const totalPages = Math.ceil(total / pageSize) || 1;
document.getElementById('resultCount').textContent = total;
if (total === 0) {{
tbody.innerHTML = '<tr><td colspan="9"><div class="no-results"><h3>😕 ఫలితాలు లేవు</h3><p>No results found. Try different search terms.</p><p style="font-size:12px;color:#bbb;margin-top:8px">💡 తెలుగులో లేదా ఆంగ్లంలో శోధించండి</p></div></td></tr>';
document.getElementById('pagination').innerHTML = '';
return;
}}
const start = (currentPage - 1) * pageSize;
const end = Math.min(start + pageSize, total);
const pageVoters = filteredVoters.slice(start, end);
let html = '';
pageVoters.forEach((v, i) => {{
const ageClass = getAgeClass(v.age);
html += '<tr>' +
'<td>' + (v.varusa_sankya || '-') + '</td>' +
'<td><strong>' + (v.house_number || '-') + '</strong></td>' +
'<td class="voter-name telugu">' + (v.voter_name || '-') + '</td>' +
'<td>' + getRelationLabel(v.relation_type) + '</td>' +
'<td class="relation-name telugu">' + (v.relation_name || '-') + '</td>' +
'<td><span class="age-badge ' + ageClass + '">' + (v.age || '-') + '</span></td>' +
'<td>' + getGenderLabel(v.gender) + '</td>' +
'<td class="epic-id">' + (v.epic_id || '-') + '</td>' +
'<td>' + (v.part_number || '-') + '</td>' +
'</tr>';
}});
tbody.innerHTML = html;
let pagHtml = '';
pagHtml += '<button onclick="goPage(' + (currentPage - 1) + ')" ' + (currentPage <= 1 ? 'disabled' : '') + '>◀ Prev</button>';
const maxButtons = 7;
let startPage = Math.max(1, currentPage - Math.floor(maxButtons / 2));
let endPage = Math.min(totalPages, startPage + maxButtons - 1);
if (endPage - startPage < maxButtons - 1) {{
startPage = Math.max(1, endPage - maxButtons + 1);
}}
if (startPage > 1) {{
pagHtml += '<button onclick="goPage(1)">1</button>';
if (startPage > 2) pagHtml += '<span class="page-info">...</span>';
}}
for (let i = startPage; i <= endPage; i++) {{
pagHtml += '<button onclick="goPage(' + i + ')" ' + (i === currentPage ? 'class="active"' : '') + '>' + i + '</button>';
}}
if (endPage < totalPages) {{
if (endPage < totalPages - 1) pagHtml += '<span class="page-info">...</span>';
pagHtml += '<button onclick="goPage(' + totalPages + ')">' + totalPages + '</button>';
}}
pagHtml += '<button onclick="goPage(' + (currentPage + 1) + ')" ' + (currentPage >= totalPages ? 'disabled' : '') + '>Next ▶</button>';
pagHtml += '<span class="page-info">Page ' + currentPage + ' of ' + totalPages + ' (' + total + ' records)</span>';
document.getElementById('pagination').innerHTML = pagHtml;
}}

function goPage(page) {{
const totalPages = Math.ceil(filteredVoters.length / pageSize) || 1;
if (page < 1 || page > totalPages) return;
currentPage = page;
renderTable();
document.querySelector('.table-wrapper').scrollTop = 0;
}}

function exportCSV() {{
const data = filteredVoters.length ? filteredVoters : allVoters;
const headers = ['id','varusa_sankya','house_number','voter_name','relation_type','relation_name','age','gender','epic_id','part_number'];
const headerLabels = ['ID','వరుస సంఖ్య','ఇంటి నం.','ఓటరు పేరు','బంధుత్వం','బంధుత్వం పేరు','వయసు','లింగం','EPIC ID','భాగం'];
let csv = '\\ufeff' + headerLabels.join(',') + '\\n';
data.forEach(v => {{
const row = headers.map(h => '"' + (v[h] || '').replace(/"/g, '""') + '"');
csv += row.join(',') + '\\n';
}});
const blob = new Blob([csv], {{ type: 'text/csv;charset=utf-8;' }});
const link = document.createElement('a');
link.href = URL.createObjectURL(blob);
link.download = 'voters_export.csv';
link.click();
}}

renderTable();
</script>
</body>
</html>'''

    html_path = os.path.join(output_dir, "voter_search.html")
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(html_content)
    print(f"✅ Created web app: {html_path}")
    return html_path


def main():
    parser = argparse.ArgumentParser(description='Extract voter data from NLPD PDFs')
    parser.add_argument('--pdfs', nargs='+', help='Specific PDF files to process')
    parser.add_argument('--dpi', type=int, default=300, help='OCR DPI (default: 300)')
    parser.add_argument('--no-web', action='store_true', help='Skip web app generation')
    parser.add_argument('--output-dir', default='.', help='Output directory')
    args = parser.parse_args()
    output_dir = args.output_dir
    os.makedirs(output_dir, exist_ok=True)
    if args.pdfs:
        pdf_files = [f for f in args.pdfs if os.path.exists(f)]
    else:
        pdf_files = sorted(glob.glob("S*_*_*.pdf"))
    if not pdf_files:
        print("❌ No PDF files found!")
        print("Usage: python3 extract_voters.py")
        print("       python3 extract_voters.py --pdfs S01_101_173.pdf S01_101_174.pdf")
        sys.exit(1)
    print(f"📄 Found {len(pdf_files)} PDF file(s) to process")
    all_voters = []
    record_id = 1
    for pdf_path in pdf_files:
        voters, info = process_pdf(pdf_path, args.dpi)
        for v in voters:
            v['id'] = record_id
            # Pre-compute English transliteration for search
            v['voter_name_en'] = telugu_to_english(v.get('voter_name', ''))
            v['relation_name_en'] = telugu_to_english(v.get('relation_name', ''))
            record_id += 1
        all_voters.extend(voters)
        print(f"  -> Total from this PDF: {len(voters)} voters")
    print(f"\n{'='*60}")
    print(f"📊 TOTAL: {len(all_voters)} voter records extracted from {len(pdf_files)} PDF(s)")
    print(f"{'='*60}")
    if not all_voters:
        print("❌ No voter data extracted. Try increasing DPI or check PDF files.")
        sys.exit(1)
    csv_path = os.path.join(output_dir, "voters_data.csv")
    save_to_csv(all_voters, csv_path)
    json_path = os.path.join(output_dir, "voters_data.json")
    save_to_json(all_voters, json_path)
    if not args.no_web:
        html_path = create_web_app(all_voters, output_dir)
        print(f"\n🌐 Open the web app: open {html_path}")
    print("\n✅ Done! You can now search voter details easily.")

if __name__ == '__main__':
    main()


