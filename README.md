# PDCN / POD Document Auto-Labelling App

Local Streamlit app for OCR-based document labelling and renaming.

The app processes scanned images and PDFs for:

- POD / Proof of Delivery
- Purchase Invoice
- Purchase Order / Hospital Order / Supply Order

It is fully rule-based and runs locally/offline. No paid APIs are used.

## Project Structure

```text
my-python-app/
|-- app.py
|-- requirements.txt
|-- packages.txt
|-- runtime.txt
|-- README.md
|-- .gitignore
|-- .streamlit/
|   `-- config.toml
|-- 01_Input_Files/
|-- 02_Processed_Files/
|-- 03_Review_Required/
|-- 04_Output_Excel/
|-- 05_Backup_Originals/
`-- 06_OCR_Cache/
```

The document folders are included with `.gitkeep` files only. Real documents, output files, backups, Excel reports, and OCR cache files are ignored by Git.

## What The App Does

- Reads `.jpg`, `.jpeg`, `.png`, and `.pdf` files from local folders or browser uploads.
- Runs Tesseract OCR with a staged performance pipeline.
- Uses filename parsing before OCR to avoid unnecessary work.
- Detects document origin first: DN Associates own invoices, supplier invoices issued to DN Associates, and hospital/CGHS/HRF/GPO order documents.
- Classifies documents into POD, Purchase Invoice, Purchase Order, or Review Required.
- Renames files using:

```text
POD_<InvoiceNo>.<extension>
PI_<InvoiceNo>.<extension>
PO_<OrderNo>.<extension>
```

- Copies originals to `05_Backup_Originals`.
- Moves processed files to `02_Processed_Files/<Batch_ID>/`.
- Moves uncertain files to `03_Review_Required/<Batch_ID>/`.
- Creates batch Excel mapping files in `04_Output_Excel`.
- Caches OCR results in `06_OCR_Cache`.
- Allows manual correction from the Streamlit review screen with only two required fields: Document Type and Document Number.

## Version 1.0 Classification Rules

The app classifies by document origin first, then by keywords:

1. Hospital, CGHS, HRF, GPO, portal, or order format -> `Purchase Order`.
2. Supplier, manufacturer, CFA, or distributor invoice issued to DN Associates -> `Purchase Invoice`.
3. DN Associates own sales invoice plus receiving proof -> `POD`.
4. DN Associates own sales invoice without receiving proof -> `Review Required` as `Possible POD / DN Invoice`.
5. Generic invoice that is not a DN Associates invoice and not a hospital order -> `Purchase Invoice`.
6. Unknown, unreadable, missing-number, or conflicting document -> `Review Required`.

POD is only selected when both are true:

- DN Associates own invoice format is detected, such as DN Associates heading/address or a DN-style invoice number.
- Receiving proof is detected, such as received, goods received, rates verified, hospital/customer stamp, seal, signature, acknowledged, checked and verified.

Supplier invoices do not become POD just because they contain handwriting, stamps, signatures, tick marks, or received notes. Hospital and institution orders also remain Purchase Order even if they contain stamp/signature/received/verified text.

The app prioritizes avoiding wrong classification. Unclear files are sent to manual review instead of being force-renamed.

## Batch Processing

Each click on `Process Documents` creates a batch:

```text
Batch_YYYYMMDD_HHMMSS
```

Batch outputs are saved like this:

```text
02_Processed_Files/Batch_YYYYMMDD_HHMMSS/
03_Review_Required/Batch_YYYYMMDD_HHMMSS/
04_Output_Excel/Batch_YYYYMMDD_HHMMSS_mapping.xlsx
```

The dashboard counts show actual current-batch counts:

- Files found: supported files in the current input queue.
- Processed folder: supported files in the current batch processed folder.
- Review folder: supported files in the current batch review folder.
- Excel folder: mapping workbooks in `04_Output_Excel`.

Manual Review defaults to the current batch only. You can choose an older batch from the review batch dropdown when needed.

The `Downloads` section stays visible after processing and after page reruns. It lets you choose the current or previous batch and download:

- Excel mapping workbook.
- ZIP of processed renamed files.
- ZIP of review-required files.

The sidebar also includes safe reset actions:

- Clear Input Queue.
- Clear Current Batch Review Files.
- Clear OCR Cache.
- Start New Batch.
- Clear Backup Originals only after ticking the explicit confirmation checkbox.

## Performance Pipeline

The app uses staged OCR:

1. Filename parser.
2. Fast OCR on the first page/image.
3. Template detection.
4. Deep OCR only when needed.
5. Manual review if confidence is low.

Sidebar options:

- Processing Mode: Fast Mode, Balanced Mode, Deep Mode.
- PDF Page Limit: 1, 2, 3, All.
- Deep scan all PDF pages.
- Enable threshold OCR.
- Enable rotation OCR when needed.

Balanced Mode is the default and is recommended for office use.

## Local Windows Setup

### 1. Install Python

Install Python 3.10 or newer:

https://www.python.org/downloads/windows/

During installation, enable:

```text
Add python.exe to PATH
```

### 2. Install Tesseract OCR

Install Tesseract:

https://github.com/UB-Mannheim/tesseract/wiki

Recommended path:

```text
C:\Program Files\Tesseract-OCR
```

Add it to your Windows `Path`, then test:

```bat
tesseract --version
```

### 3. Install Poppler

PDF OCR needs Poppler:

https://github.com/oschwartz10612/poppler-windows/releases/

Extract Poppler and add the `bin` folder to your Windows `Path`, for example:

```text
C:\poppler\Library\bin
```

Test it:

```bat
pdftoppm -h
```

### 4. Create Virtual Environment

```bat
cd path\to\my-python-app
python -m venv .venv
.venv\Scripts\activate
```

### 5. Install Dependencies

```bat
pip install -r requirements.txt
```

### 6. Run App

```bat
streamlit run app.py
```

## macOS Setup

```bash
brew install tesseract poppler
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Streamlit Community Cloud Deployment

This repository includes:

- `requirements.txt` for Python dependencies.
- `packages.txt` for system packages: Tesseract and Poppler.
- `runtime.txt` for Python version.
- `.streamlit/config.toml` for Streamlit settings.

Deploy settings:

```text
Repository: my-python-app
Branch: main
Main file path: app.py
```

On Streamlit Cloud, upload documents in the app under `Upload Documents`. The `/mount/src/...` path shown in the sidebar is the temporary server folder, not a folder on your computer.

After processing online, use the download buttons for:

- Excel mapping file.
- Renamed processed files ZIP.
- Review required files ZIP.

Important: Streamlit Cloud cannot directly browse files on your Windows or Mac computer. For real business use with local network folders and private documents, the local version is still recommended.

## GitHub Push

After creating the GitHub repository named `my-python-app`, push from this folder:

```bash
git init
git branch -M main
git add .
git commit -m "Deploy Streamlit document labeling app"
git remote add origin https://github.com/mohitm-supe/my-python-app.git
git push -u origin main
```
