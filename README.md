# AI-Assisted Knowledge Capture and Query System

A proof-of-concept system that captures procedural knowledge from recorded demonstrations (video/audio) and makes it searchable through natural language queries.

## How It Works

1. **Upload** a video or audio recording of a procedure/demonstration
2. **Process** — the system automatically:
   - Transcribes speech to text (Whisper, runs locally)
   - Segments the transcript into procedural steps (Claude AI)
   - Extracts metadata: tools, actions, warnings, tips (Claude AI)
3. **Query** — ask natural language questions and get answers with timestamp references

## Setup

### Prerequisites

- Python 3.10+
- [ffmpeg](https://ffmpeg.org/) installed and on your PATH (required by Whisper)
- An [Anthropic API key](https://console.anthropic.com/)

### Install ffmpeg

```bash
# macOS
brew install ffmpeg

# Ubuntu/Debian
sudo apt install ffmpeg

# Windows (via chocolatey)
choco install ffmpeg
```

### Install Python dependencies

```bash
cd capstone_project
python -m venv venv
source venv/bin/activate   # On Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### Configure API key

```bash
cp .env.example .env
# Edit .env and add your Anthropic API key
```

### Run

```bash
python app.py
```

Open http://localhost:5000 in your browser.

## Project Structure

```
capstone_project/
├── app.py              # Flask web server and API endpoints
├── config.py           # Configuration (API keys, paths, model settings)
├── database.py         # SQLite schema and CRUD operations
├── processing.py       # AI pipeline: transcribe → segment → extract
├── requirements.txt    # Python dependencies
├── .env.example        # Template for API key configuration
├── templates/
│   └── index.html      # Single-page web interface
├── static/
│   ├── style.css       # UI styles
│   └── app.js          # Frontend logic (upload, polling, query)
└── uploads/            # Uploaded media files (gitignored)
```

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/` | Web interface |
| `POST` | `/api/upload` | Upload a media file |
| `POST` | `/api/process/<id>` | Start processing a recording |
| `GET` | `/api/status/<id>` | Check processing status |
| `GET` | `/api/recordings` | List all recordings |
| `GET` | `/api/recording/<id>` | Full details for one recording |
| `POST` | `/api/query` | Ask a natural language question |

## Technical Decisions

- **Whisper (local)** for transcription — no additional API costs, works offline
- **Claude API** for AI processing — handles segmentation, extraction, and Q&A
- **SQLite** for storage — zero configuration, single file, good enough for prototype
- **Flask** for the web server — lightweight, familiar, minimal boilerplate
- **Threading** for background processing — avoids blocking the web server during transcription

## Limitations (Prototype Scope)

- No user authentication
- Single-user / single-processing at a time
- Basic keyword search (production would use vector similarity / RAG)
- Full knowledge context sent to Claude for Q&A (won't scale past ~50 recordings)
- No video playback integration (timestamps shown but not clickable)
