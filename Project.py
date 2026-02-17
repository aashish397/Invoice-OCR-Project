import os
import re
import cv2
import numpy as np
import pandas as pd
from PIL import Image
from pdf2image import convert_from_path
from paddleocr import PaddleOCR
import warnings

warnings.filterwarnings('ignore')

# ==================== CONFIG ====================
POPPLER_PATH = r"C:\Users\Aashish Baghel\Desktop\poppler-25.12.0\Library\bin"
DPI = 300
OUTPUT_EXCEL = r"D:\invoices\FINAL_INVOICE.xlsx"

os.environ["FLAGS_use_mkldnn"] = "0"
os.environ["FLAGS_enable_onednn"] = "0"

print("🔧 Initializing OCR...")
ocr = PaddleOCR(use_angle_cls=True, lang='en', show_log=False)
print("✅ Ready\n")


# ==================== LOAD IMAGE ====================
def load_images(path):
    if path.lower().endswith(".pdf"):
        pages = convert_from_path(path, dpi=DPI, poppler_path=POPPLER_PATH)
        return [np.array(p) for p in pages]
    return [np.array(Image.open(path))]


# ==================== RUN OCR ====================
def run_ocr(images):
    all_pages = []

    for img in images:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)

        result = ocr.ocr(img, cls=True)

        elements = []
        if result and result[0]:
            for det in result[0]:
                box = det[0]
                text, conf = det[1]

                x_coords = [p[0] for p in box]
                y_coords = [p[1] for p in box]

                elements.append({
                    'text': text,
                    'x_min': min(x_coords),
                    'x_max': max(x_coords),
                    'y_min': min(y_coords),
                    'y_max': max(y_coords),
                    'x_center': sum(x_coords) / 4,
                    'y_center': sum(y_coords) / 4,
                })

        elements.sort(key=lambda e: (e['y_center'], e['x_center']))
        all_pages.append(elements)

    return all_pages


# ==================== EXTRACT COMPLETE SUMMARY ====================
def extract_complete_summary(elements):
    """Extract ALL invoice fields"""

    print("\n🔍 EXTRACTING INVOICE FIELDS...")
    print("=" * 60)

    def find_value(label_pattern, value_pattern=None):
        for i, elem in enumerate(elements):
            if re.search(label_pattern, elem['text'], re.I):
                label_x = elem['x_center']
                label_y = elem['y_center']

                # Same element check
                if value_pattern:
                    m = re.search(value_pattern, elem['text'], re.I)
                    if m:
                        return m.group(1).strip()

                # Scan BELOW in SAME COLUMN
                for j in range(i + 1, min(i + 15, len(elements))):
                    cand = elements[j]
                    same_column = abs(cand['x_center'] - label_x) < 60
                    below_label = cand['y_center'] > label_y

                    if same_column and below_label:
                        if value_pattern:
                            m = re.search(value_pattern, cand['text'], re.I)
                            if m:
                                return m.group(1).strip()
                        else:
                            return cand['text'].strip()
        return ""

    fields = {}

    # ==================== INVOICE NUMBER ====================
    fields['Invoice Number'] = ""

    for i, elem in enumerate(elements):

        text = elem['text'].strip().lower()

        if "invoice" in text:

            label_x = elem['x_center']
            label_y = elem['y_center']

            for j in range(i + 1, min(i + 12, len(elements))):

                cand = elements[j]
                val = cand['text'].strip()

                if cand['y_center'] <= label_y:
                    continue

                if abs(cand['x_center'] - label_x) > 80:
                    continue

                if not re.search(r'\d', val):
                    continue

                if re.search(r'\d{1,2}[-/]\w+[-/]\d{2,4}', val):
                    continue

                if re.match(r'^[A-Z0-9\-\/]{3,25}$', val, re.I):
                    fields['Invoice Number'] = val
                    break

            if fields['Invoice Number']:
                break

    # ==================== INVOICE DATE ====================
    fields['Invoice Date'] = (
            find_value(r'dated|invoice\s*date', r'[:\-]?\s*(\d{1,2}[-/]\w+[-/]\d+)') or
            find_value(r'^date$', r'[:\-]?\s*(\d{1,2}[-/]\w+[-/]\d+)') or
            ""
    )

    # ==================== DEBUG: SHOW ALL NUMERIC TEXT ====================
    # print("\n===== DEBUG ALL NUMERIC TEXT =====")
    # for e in elements:
    #     raw = e['text']
    #     cleaned = raw.replace(",", "").strip()
    #     if re.search(r'\d', cleaned):
    #         print("RAW:", repr(raw), " | CLEANED:", cleaned)
    # print("==================================\n")
    #
    # ==================== GRAND TOTAL (OCR-TOLERANT) ====================
    fields['Grand Total'] = ""

    for i, elem in enumerate(elements):

        raw_text = elem['text']
        text_lower = raw_text.lower()

        # Detect total anchor even if merged
        if "total" in text_lower:

            # Check same element first
            possible_texts = [raw_text]

            # Also check next 3 nearby elements
            for j in range(i + 1, min(i + 4, len(elements))):
                possible_texts.append(elements[j]['text'])

            for candidate in possible_texts:

                cleaned = candidate.replace(",", "").strip()

                # Extract numeric part even if corrupted
                match = re.search(r'\d+\.\d*', cleaned)

                if match:
                    number_str = match.group()

                    # Remove trailing dot if exists
                    if number_str.endswith("."):
                        number_str = number_str[:-1]

                    try:
                        value = float(number_str)

                        # Ignore very small numbers (like 0.5 or 35.00 qty)
                        if value > 50000:
                            fields['Grand Total'] = f"{value:.2f}"
                            break
                    except:
                        pass

            if fields['Grand Total']:
                break

    # print("   ✓ Invoice Number:", fields['Invoice Number'])
    # print("   ✓ Invoice Date:", fields['Invoice Date'])
    # print("   ✓ Grand Total:", fields['Grand Total'] if fields['Grand Total'] else "Not found")

    return fields
# ==================== GROUP INTO ROWS ====================
def group_into_rows(elements, threshold=15):
    if not elements:
        return []

    y_values = [e['y_center'] for e in elements]
    avg_gap = sum(
        abs(y_values[i] - y_values[i - 1])
        for i in range(1, len(y_values))
    ) / max(len(y_values) - 1, 1)

    adaptive_threshold = max(threshold, avg_gap * 0.8)

    rows = []
    current_row = [elements[0]]

    for elem in elements[1:]:
        if abs(elem['y_center'] - current_row[0]['y_center']) <= adaptive_threshold:
            current_row.append(elem)
        else:
            current_row.sort(key=lambda e: e['x_center'])
            rows.append(current_row)
            current_row = [elem]

    if current_row:
        current_row.sort(key=lambda e: e['x_center'])
        rows.append(current_row)

    return rows


# ==================== FIND TABLE ====================
def find_table_boundaries(rows):
    """Find table start and end"""

    header_idx = None
    header_rows = []

    HEADER_KEYWORDS = ['description', 'item', 'particular', 'product',
                       'qty', 'quantity', 'rate', 'price', 'amount', 'value', 'no', 'sl']

    for i in range(len(rows) - 1):
        merged_text = (
                ' '.join(e['text'].lower() for e in rows[i]) + ' ' +
                ' '.join(e['text'].lower() for e in rows[i + 1])
        )

        hit_count = sum(1 for kw in HEADER_KEYWORDS if kw in merged_text)

        if hit_count >= 3:
            header_idx = i
            header_rows = rows[i] + rows[i + 1]
            header_texts = [e['text'] for e in header_rows]
            print(f"   ✓ Table header (merged) at rows {i},{i + 1}: {header_texts}")
            break

    if header_idx is None:
        print("   ✗ No table header found")
        return None, None, []

    # Get column positions from header
    header_row = rows[header_idx]
    columns = []
    for elem in header_row:
        columns.append({
            'name': elem['text'],
            'x_min': elem['x_min'],
            'x_max': elem['x_max'],
            'x_center': elem['x_center']
        })

    # Find table end
    end_idx = len(rows)

    if header_row and isinstance(header_row, list):
        y_values = [c.get("y_center", 0) for c in header_row if isinstance(c, dict)]
        last_y = int(sum(y_values) / len(y_values)) if y_values else 0
    else:
        last_y = 0

    for i in range(header_idx + 1, len(rows)):
        row = rows[i]
        row_text = ' '.join([e['text'].lower() for e in row])

        footer_keywords = ['subtotal', 'cgst', 'sgst', 'igst', 'grand total', 'net amount', 'balance']

        if any(kw in row_text for kw in footer_keywords):
            if 'tcs' in row_text and len(row) >= 3:
                continue
            end_idx = i
            print(f"   ✓ Table ends at row {i} (footer detected)")
            break

        if row:
            current_y = row[0]['y_center']
        else:
            current_y = last_y

        has_number = bool(re.search(r'\d', row_text))

        if (current_y - last_y > 70) and (not has_number) and i > header_idx + 3:
            end_idx = i
            print(f"   ✓ Table ends at row {i} (large gap)")
            break

        last_y = current_y

    return header_idx, end_idx, columns

# ==================== EXTRACT LINE ITEMS ====================
def extract_line_items(rows, header_idx, end_idx, columns):
    print("\n🚨 extract_line_items FUNCTION CALLED 🚨\n")

    """Extract line items with improved column mapping"""

    if header_idx is None:
        return pd.DataFrame()

    # ==================== FIX: Better Column Detection ====================
    print(f"\n   🔍 Detecting columns from {len(columns)} header elements...")

    # Get ALL elements from table area to analyze column positions
    all_table_elements = []
    for i in range(header_idx + 1, min(header_idx + 20, end_idx)):
        all_table_elements.extend(rows[i])

    # Find X positions where numbers cluster (these are numeric columns)
    x_positions = [e['x_center'] for e in all_table_elements if re.search(r'\d', e['text'])]

    clusters = []

    # Cluster X positions to find columns
    if x_positions:
        x_positions.sort()
        clusters = []
        current_cluster = [x_positions[0]]

        for x in x_positions[1:]:
            if x - current_cluster[-1] < 50:  # Same column
                current_cluster.append(x)
            else:
                clusters.append(sum(current_cluster) / len(current_cluster))
                current_cluster = [x]

        if current_cluster:
            clusters.append(sum(current_cluster) / len(current_cluster))

        print(f"   ✓ Detected {len(clusters)} numeric column positions: {[int(c) for c in clusters]}")

    # Map columns
    col_map = {}

    for col in columns:
        name_lower = col['name'].lower()
        if 'sl' in name_lower or 'sr' in name_lower or name_lower in ['no', '#']:
            col_map['sl'] = col
        elif 'desc' in name_lower or 'item' in name_lower or 'particular' in name_lower:
            col_map['desc'] = col
        elif 'qty' in name_lower or 'qnty' in name_lower:
            col_map['qty'] = col
        elif 'rate' in name_lower or 'price' in name_lower or 'unit' in name_lower:
            col_map['rate'] = col
        elif 'amount' in name_lower or 'value' in name_lower or 'total' in name_lower:
            col_map['amount'] = col

    # ==================== FIX: Auto-detect missing columns ====================
    if 'amount' not in col_map and len(clusters) > 0:
        # Rightmost numeric column is usually amount
        col_map['amount'] = {
            'x_center': clusters[-1],
            'x_min': clusters[-1] - 50,
            'x_max': clusters[-1] + 50,
            'name': 'Amount'
        }
        print(f"   ✓ Auto-detected Amount column at x={int(clusters[-1])}")

    if 'rate' not in col_map and len(clusters) > 1:
        # Second from right is usually rate
        col_map['rate'] = {
            'x_center': clusters[-2],
            'x_min': clusters[-2] - 50,
            'x_max': clusters[-2] + 50,
            'name': 'Rate'
        }
        print(f"   ✓ Auto-detected Rate column at x={int(clusters[-2])}")

    if 'qty' not in col_map and len(clusters) > 2:
        # Third from right is usually qty
        col_map['qty'] = {
            'x_center': clusters[-3],
            'x_min': clusters[-3] - 50,
            'x_max': clusters[-3] + 50,
            'name': 'Qty'
        }
        print(f"   ✓ Auto-detected Qty column at x={int(clusters[-3])}")

    # Description is leftmost non-numeric area
    if 'desc' not in col_map:
        col_map['desc'] = {
            'x_center': min(clusters) - 120 if clusters else 350,
            'x_min': 50,
            'x_max': min(clusters) - 20 if clusters else 900
        }

    print(f"   ✓ Final column mapping: {list(col_map.keys())}")

    # ================= ROW BASED EXTRACTION (FIXED VERSION) =================
    items = []
    auto_sl = 1
    footer_rows_collected = []

    for row in rows[header_idx + 1:end_idx]:
        row_sorted = sorted(row, key=lambda x: x['x_center'])
        row_text_full = " ".join(e['text'] for e in row_sorted)
        row_text_lower = row_text_full.lower()

        numeric_values = []

        # 👇 your new numeric cleaning block goes here
        for e in row_sorted:

            raw = e['text']
            val = raw.replace(',', '').strip()
            val = re.sub(r'cs$', '', val, flags=re.I)
            val = re.sub(r'\.$', '', val)
            # Step 3.5: fix leading dot (.00 → 0.00)
            if val.startswith('.'):
                val = '0' + val

            if val.count('.') > 1:
                parts = val.split('.')
                val = ''.join(parts[:-1]) + '.' + parts[-1]

            if re.match(r'^\d+(\.\d+)?$', val):
                numeric_values.append(val)

        # ------------------------
        # FOOTER DETECTION
        # ------------------------
        if any(k in row_text_lower for k in ['tcs', 'round', 'chargeable']):
            print("📌 CLASSIFIED AS: FOOTER ADJUSTMENT")

            amount_val = numeric_values[-1] if numeric_values else ""

            footer_rows_collected.append({
                'Sl No': "",
                'Description': row_text_full.strip(),
                'Qty': "",
                'Rate': "",
                'Amount': amount_val
            })
            continue

        # ------------------------
        # TOTAL ROW
        # ------------------------
        if 'total' in row_text_lower:

            qty_val = ""
            amount_val = ""

            if len(numeric_values) >= 1:
                amount_val = numeric_values[-1]

            if len(numeric_values) >= 2:
                qty_val = numeric_values[-2]

            footer_rows_collected.append({
                'Sl No': "",
                'Description': row_text_full.strip(),
                'Qty': qty_val,
                'Rate': "",
                'Amount': amount_val
            })
            continue

        # ------------------------
        # PRODUCT ROW VALIDATION (FINAL CORRECT VERSION)
        # ------------------------
        if len(numeric_values) < 2:
            continue

        rate_val = numeric_values[-2]
        amount_val = numeric_values[-1]


        # SMART QTY DETECTION (FINAL STABLE VERSION)
        # ------------------------

        qty_val = ""

        if len(numeric_values) >= 3:

            first_val = numeric_values[0]

            try:
                first_float = float(first_val)
                rate_float = float(rate_val)
                amount_float = float(amount_val)

                # 🔥 OCR rounding tolerant comparison
                if first_float == 0.0 and abs(rate_float - amount_float) < 1:
                    qty_val = "1.00"

                elif first_float == 0.0:
                    qty_val = ""

                elif abs(rate_float - amount_float) < 1:
                    qty_val = "1.00"

                elif first_float <= 100:
                    qty_val = first_val

            except:
                qty_val = ""

        elif len(numeric_values) == 2:
            try:
                rate_float = float(numeric_values[-2])
                amount_float = float(numeric_values[-1])

                if abs(rate_float - amount_float) < 1:
                    qty_val = "1.00"
            except:
                qty_val = ""

        # ------------------------
        # STRICT FINAL AMOUNT FIX
        # ------------------------

        try:
            qty_float = float(qty_val) if qty_val else 1.0
            rate_float = float(rate_val)

            calculated_amount = round(qty_float * rate_float, 2)

            rate_val = f"{rate_float:.2f}"
            amount_val = f"{calculated_amount:.2f}"
            qty_val = f"{qty_float:.2f}"

        except:
            pass

        # Description extraction (left of qty column)
        desc_parts = []
        for e in row_sorted:
            if e['x_center'] < col_map['qty']['x_center'] - 50:
                desc_parts.append(e['text'])

        desc = " ".join(desc_parts).strip()
        # Remove leading serial number (1,2,3 etc stuck with text)
#        desc = re.sub(r'^\d+\s*', '', desc).strip()

        # Fix missing space between number and text
        desc = re.sub(r'(\d)([A-Za-z])', r'\1 \2', desc)

        # Fix missing space before ML
        desc = re.sub(r'(\d)(ML)', r'\1 \2', desc)

        if len(desc) < 5:
            continue

        # ------------------------
        # FINAL CHECK BEFORE APPEND
        # ------------------------


        items.append({
            'Sl No': str(auto_sl),
            'Description': desc,
            'Qty': qty_val,
            'Rate': rate_val,
            'Amount': amount_val
        })

        auto_sl += 1

    # Append footer rows at bottom
    items.extend(footer_rows_collected)

    return pd.DataFrame(items), end_idx


# ==================== SAVE TO EXCEL ====================
def save_to_excel_flat(final_df, path):
    """
    Save single flat Excel sheet where
    invoice summary is repeated for each line item
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)

    with pd.ExcelWriter(path, engine='openpyxl') as writer:
        final_df.to_excel(
            writer,
            sheet_name='Invoice_Data',
            index=False
        )

        # Auto-adjust column width
        sheet = writer.sheets['Invoice_Data']
        for column in sheet.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            sheet.column_dimensions[column_letter].width = min(max_length + 2, 70)


# ==================== CLEAN AMOUNT ====================
def clean_amount(val):
    if pd.isna(val):
        return None

    val = str(val).strip().replace(',', '')

    val = re.sub(r'[^0-9.]', '', val)

    match = re.search(r'\d+\.\d{1,2}|\d+', val)
    if match:
        val = match.group()

    try:
        return float(val)
    except:
        return None


# ==================== MAIN ====================
def main():
    print("=" * 60)
    print("📄 COMPLETE INVOICE EXTRACTOR")
    print("=" * 60)

    path = input("\n📂 Invoice path: ").strip()

    if not os.path.exists(path):
        print("❌ File not found")
        return

    # Load
    print("\n⏳ Loading...")
    images = load_images(path)
    print(f"✓ {len(images)} page(s)")

    # OCR
    print("\n⏳ OCR...")
    pages = run_ocr(images)
    print(f"✓ {sum(len(p) for p in pages)} elements")

    # Process
    all_items = []
    summary = None

    for page_num, elements in enumerate(pages, 1):
        print(f"\n📄 PAGE {page_num}")
        print("=" * 60)

        print("\n--- DEBUG OCR TEXT (TOP AREA) ---")
        for e in elements:
            if e['y_center'] < 400:  # only top area
                print(f"{e['text']}  |  x={int(e['x_center'])}  y={int(e['y_center'])}")

        # Extract summary from first page
        if page_num == 1:
            summary = extract_complete_summary(elements)

        # Group into rows
        rows = group_into_rows(elements)
        print(f"\n   ✓ {len(rows)} rows detected")

        # Find table
        header_idx, end_idx, columns = find_table_boundaries(rows)

        if header_idx is not None:
            items, footer_start_idx = extract_line_items(rows, header_idx, end_idx, columns)
            all_items.append(items)

            print(f"\n   ✓ {len(items)} line items extracted")

    # ==================== COMBINE ALL LINE ITEMS ====================
    items_df = pd.concat(all_items, ignore_index=True) if all_items else pd.DataFrame()

    # ==================== FLATTEN SUMMARY WITH LINE ITEMS ====================
    if summary is not None and len(items_df) > 0:
        summary_df = pd.DataFrame([summary])
        summary_repeated = pd.concat(
            [summary_df] * len(items_df),
            ignore_index=True
        )

        final_df = pd.concat(
            [
                summary_repeated.reset_index(drop=True),
                items_df.reset_index(drop=True)
            ],
            axis=1
        )
    else:
        final_df = pd.DataFrame()

    # ==================== SET FINAL COLUMN ORDER ====================
    expected_cols = [
        'Invoice Number',
        'Invoice Date',
        'Grand Total',
        'Description',
        'Qty',
        'Rate',
        'Amount'
    ]

    final_df = final_df.reindex(columns=expected_cols)

    # ==================== WRITE FINAL EXCEL ====================
    save_to_excel_flat(final_df, OUTPUT_EXCEL)

    # ==================== DISPLAY ====================
    print("\n" + "=" * 60)
    print("📋 INVOICE SUMMARY")
    print("=" * 60)
    print(pd.DataFrame([summary]).T.to_string(header=False))

    print("\n" + "=" * 60)
    print(f"📋 LINE ITEMS ({len(items_df)} items)")
    print("=" * 60)
    if len(items_df) > 0:
        print(items_df.to_string(index=False))

    print("\n" + "=" * 60)
    print(f"✅ EXCEL CREATED: {OUTPUT_EXCEL}")                                                                
    print("=" * 60)


if __name__ == "__main__":
    main()

