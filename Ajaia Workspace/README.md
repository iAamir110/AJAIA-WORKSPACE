# WorkSpace

Lightweight collaborative document editor built for the Ajaia.ai AI-Native Full Stack Developer Assessment.

## Technology Stack

- Python 3.11+
- FastAPI
- SQLAlchemy
- SQLite (local development; PostgreSQL-ready via `DATABASE_URL`)
- Jinja2
- Pydantic Settings
- Pytest

## Setup

### 1. Create a Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install Dependencies

```powershell
pip install -r requirements.txt
```

### 3. Configure Environment

```powershell
Copy-Item .env.example .env
```

Update `SECRET_KEY` and other variables in `.env` as needed.

## Running the Application

```powershell
uvicorn app.main:app --reload
```

- Landing page: `http://127.0.0.1:8000/`
- Health endpoint: `http://127.0.0.1:8000/health`

## Running Tests

```powershell
pytest
```

## Demo Users & Seeding

Configure demo user passwords in `.env`:

```env
DEMO_AAMIR_PASSWORD=your-password-1
DEMO_ALI_PASSWORD=your-password-2
```

Run the idempotent seed script:

```powershell
python -m app.seed
```

This creates:
- `aamir@example.com` (Name: Aamir)
- `ali@example.com` (Name: Ali)

## Document Management & Rich Text Editor

Authenticated users can:
- Create documents from the dashboard (`+ New Document`)
- Open documents in the Quill.js rich text editor (`/documents/{id}`)
- Edit with formatting (headings, font sizes, bold/italic/underline, lists, alignment, undo/redo)
- Rely on debounced autosave (1000ms) and save-before-navigation
- Rename or delete their own documents from the dashboard

## File Upload & Document Import

Authenticated users can import `.txt`, `.md`, and `.docx` files (up to 5 MB) from the dashboard via **Import Document** (`POST /api/documents/import`). Imported content is converted to sanitized HTML and opened directly in the Quill.js editor.

## Document Sharing & Permissions

Document owners can share documents with registered users as **Editor** (view + edit) or **Viewer** (read-only) from the editor's **Share** modal, update permission levels, or revoke access at any time. Shared documents appear under **Shared With Me** on the recipient's dashboard.
