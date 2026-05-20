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
- Detects document templates for DN Associates, CGHS, HRF/GPO, hospital orders, Sun Pharma, Alembic, and generic supplier invoices.
- Classifies documents into POD, Purchase Invoice, Purchase Order, or Review Required.
- Renames files using:

```text
<InvoiceNo>_POD.<extension>
<InvoiceNo>_PI.<extension>
<OrderNo>_<Customer>_PO.<extension>
```

- Copies originals to `05_Backup_Originals`.
- Moves processed files to `02_Processed_Files`.
- Moves uncertain files to `03_Review_Required`.
- Creates Excel mapping files in `04_Output_Excel`.
- Caches OCR results in `06_OCR_Cache`.
- Allows manual correction from the Streamlit review screen.

## Classification Priority

The app uses this hierarchy:

1. Template-specific strong classification.
2. Strong hospital order / purchase order detection.
3. DN-style POD detection.
4. Supplier purchase invoice detection.
5. Generic purchase invoice detection.
6. Review Required.

The app prioritizes avoiding wrong classification. Unclear files are sent to manual review instead of being force-renamed.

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
