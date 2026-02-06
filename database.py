"""
Database module for the Knowledge Capture system.

Uses SQLite to store:
  - Recordings: metadata about each uploaded file
  - Segments: procedural steps extracted from each recording
  - Metadata: structured info (tools, warnings, tips) tied to segments
  - Forms: uploaded PDF forms and their identified fields
  - Form fill results: AI-generated answers for form fields from recordings

The schema is intentionally simple for this prototype. A production system
would likely use PostgreSQL with full-text search or a vector database.
"""

import sqlite3
import json
from config import DATABASE_PATH


def get_db():
    """
    Open a connection to the SQLite database.

    Returns a connection with row_factory set so query results behave
    like dictionaries (access columns by name instead of index).
    """
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # Better concurrent read performance
    return conn


def init_db():
    """
    Create all tables if they don't exist yet.

    Called once on app startup. Safe to call multiple times since
    we use IF NOT EXISTS.
    """
    conn = get_db()
    cursor = conn.cursor()

    # --- Recordings table ---
    # One row per uploaded file. Tracks processing status so the frontend
    # can show progress ("uploading" → "transcribing" → "processing" → "done").
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS recordings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            original_name TEXT NOT NULL,
            file_path TEXT NOT NULL,
            status TEXT DEFAULT 'uploaded',
            transcript TEXT,
            duration_seconds REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            processed_at TIMESTAMP
        )
    """)

    # --- Segments table ---
    # Each row is one procedural step extracted by Claude from the transcript.
    # Linked to a recording via foreign key.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recording_id INTEGER NOT NULL,
            step_number INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            start_time REAL,
            end_time REAL,
            FOREIGN KEY (recording_id) REFERENCES recordings(id)
        )
    """)

    # --- Metadata table ---
    # Structured info extracted from each segment: tools mentioned,
    # warnings given, expert tips, etc. Stored as key-value pairs
    # so we can search across all metadata types.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS metadata (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recording_id INTEGER NOT NULL,
            segment_id INTEGER,
            meta_type TEXT NOT NULL,
            content TEXT NOT NULL,
            FOREIGN KEY (recording_id) REFERENCES recordings(id),
            FOREIGN KEY (segment_id) REFERENCES segments(id)
        )
    """)

    # --- Forms table ---
    # One row per uploaded PDF form. Tracks parsing status so the frontend
    # can show progress ("uploaded" → "parsing" → "parsed" → "error").
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS forms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT NOT NULL,
            original_name TEXT NOT NULL,
            file_path TEXT NOT NULL,
            raw_text TEXT,
            field_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'uploaded',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # --- Form fields table ---
    # Each row is one field/question identified in a parsed form.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS form_fields (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            form_id INTEGER NOT NULL,
            field_number INTEGER NOT NULL,
            field_label TEXT NOT NULL,
            field_type TEXT DEFAULT 'text',
            page_number INTEGER,
            FOREIGN KEY (form_id) REFERENCES forms(id)
        )
    """)

    # --- Form fill results table ---
    # One row per fill attempt (one form + one recording = one result).
    # Allows filling the same form against different recordings.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS form_fill_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            form_id INTEGER NOT NULL,
            recording_id INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (form_id) REFERENCES forms(id),
            FOREIGN KEY (recording_id) REFERENCES recordings(id)
        )
    """)

    # --- Form fill answers table ---
    # Individual field answers within a fill result. Each row is one
    # AI-generated answer with a confidence level and optional timestamp.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS form_fill_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            result_id INTEGER NOT NULL,
            field_id INTEGER NOT NULL,
            answer TEXT NOT NULL,
            confidence TEXT DEFAULT 'found',
            source_timestamp TEXT,
            FOREIGN KEY (result_id) REFERENCES form_fill_results(id),
            FOREIGN KEY (field_id) REFERENCES form_fields(id)
        )
    """)

    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# CRUD helpers — keep database operations out of the route handlers
# ---------------------------------------------------------------------------

def create_recording(filename, original_name, file_path):
    """Insert a new recording row and return its ID."""
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO recordings (filename, original_name, file_path) VALUES (?, ?, ?)",
        (filename, original_name, file_path)
    )
    conn.commit()
    recording_id = cursor.lastrowid
    conn.close()
    return recording_id


def update_recording_status(recording_id, status, **kwargs):
    """
    Update a recording's status and optionally set other fields.

    Example:
        update_recording_status(1, "done", transcript="Hello world...")
    """
    conn = get_db()
    # Build the SET clause dynamically from kwargs
    fields = ["status = ?"]
    values = [status]
    for key, value in kwargs.items():
        fields.append(f"{key} = ?")
        values.append(value)
    values.append(recording_id)

    conn.execute(
        f"UPDATE recordings SET {', '.join(fields)} WHERE id = ?",
        values
    )
    conn.commit()
    conn.close()


def save_segments(recording_id, segments):
    """
    Save a list of procedural step segments for a recording.

    Each segment dict should have: step_number, title, description,
    start_time, end_time.
    """
    conn = get_db()
    segment_ids = []
    for seg in segments:
        cursor = conn.execute(
            """INSERT INTO segments
               (recording_id, step_number, title, description, start_time, end_time)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (recording_id, seg["step_number"], seg["title"],
             seg["description"], seg.get("start_time"), seg.get("end_time"))
        )
        segment_ids.append(cursor.lastrowid)
    conn.commit()
    conn.close()
    return segment_ids


def save_metadata(recording_id, metadata_items):
    """
    Save extracted metadata (tools, warnings, tips, etc.).

    Each item dict should have: meta_type, content, and optionally segment_id.
    """
    conn = get_db()
    for item in metadata_items:
        conn.execute(
            """INSERT INTO metadata
               (recording_id, segment_id, meta_type, content)
               VALUES (?, ?, ?, ?)""",
            (recording_id, item.get("segment_id"), item["meta_type"], item["content"])
        )
    conn.commit()
    conn.close()


def get_recording(recording_id):
    """Fetch a single recording by ID."""
    conn = get_db()
    row = conn.execute("SELECT * FROM recordings WHERE id = ?", (recording_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_recordings():
    """Fetch all recordings, newest first."""
    conn = get_db()
    rows = conn.execute("SELECT * FROM recordings ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def search_knowledge(query_text):
    """
    Simple keyword search across transcripts, segments, and metadata.

    This is a basic LIKE-based search. A production system would use
    full-text search (FTS5) or vector similarity search for better results.
    Returns matching segments and metadata with their recording context.
    """
    conn = get_db()
    results = []

    # Search in segments (procedural steps)
    segment_rows = conn.execute("""
        SELECT s.*, r.original_name, r.filename
        FROM segments s
        JOIN recordings r ON s.recording_id = r.id
        WHERE s.title LIKE ? OR s.description LIKE ?
        ORDER BY s.recording_id, s.step_number
    """, (f"%{query_text}%", f"%{query_text}%")).fetchall()

    for row in segment_rows:
        results.append({
            "type": "segment",
            "recording_name": row["original_name"],
            "recording_id": row["recording_id"],
            "step_number": row["step_number"],
            "title": row["title"],
            "description": row["description"],
            "start_time": row["start_time"],
            "end_time": row["end_time"],
        })

    # Search in metadata (tools, warnings, tips)
    meta_rows = conn.execute("""
        SELECT m.*, r.original_name, r.filename
        FROM metadata m
        JOIN recordings r ON m.recording_id = r.id
        WHERE m.content LIKE ?
        ORDER BY m.recording_id
    """, (f"%{query_text}%",)).fetchall()

    for row in meta_rows:
        results.append({
            "type": "metadata",
            "meta_type": row["meta_type"],
            "recording_name": row["original_name"],
            "recording_id": row["recording_id"],
            "content": row["content"],
            "segment_id": row["segment_id"],
        })

    conn.close()
    return results


def get_full_knowledge_context():
    """
    Retrieve ALL stored knowledge for use as context in AI-powered Q&A.

    Returns a structured text summary of every recording's transcript,
    segments, and metadata. This gets fed to Claude so it can answer
    natural language questions about the captured knowledge.

    For a prototype with a handful of recordings this is fine. A production
    system would use retrieval-augmented generation (RAG) with embeddings
    to only pull relevant context.
    """
    conn = get_db()
    recordings = conn.execute(
        "SELECT * FROM recordings WHERE status = 'done' ORDER BY created_at"
    ).fetchall()

    context_parts = []
    for rec in recordings:
        rec_id = rec["id"]
        parts = [f"\n=== Recording: {rec['original_name']} ==="]

        if rec["transcript"]:
            parts.append(f"Full Transcript:\n{rec['transcript']}")

        # Get all segments for this recording
        segments = conn.execute(
            "SELECT * FROM segments WHERE recording_id = ? ORDER BY step_number",
            (rec_id,)
        ).fetchall()
        if segments:
            parts.append("\nProcedural Steps:")
            for seg in segments:
                time_ref = ""
                if seg["start_time"] is not None:
                    time_ref = f" [{_format_time(seg['start_time'])}]"
                parts.append(
                    f"  Step {seg['step_number']}: {seg['title']}{time_ref}\n"
                    f"    {seg['description']}"
                )

        # Get all metadata for this recording
        meta = conn.execute(
            "SELECT * FROM metadata WHERE recording_id = ? ORDER BY meta_type",
            (rec_id,)
        ).fetchall()
        if meta:
            parts.append("\nExtracted Information:")
            for m in meta:
                parts.append(f"  [{m['meta_type'].upper()}] {m['content']}")

        context_parts.append("\n".join(parts))

    conn.close()
    return "\n\n".join(context_parts)


def _format_time(seconds):
    """Convert seconds (float) to MM:SS format for display."""
    if seconds is None:
        return "00:00"
    mins = int(seconds) // 60
    secs = int(seconds) % 60
    return f"{mins:02d}:{secs:02d}"


# ---------------------------------------------------------------------------
# Form CRUD helpers
# ---------------------------------------------------------------------------

def create_form(filename, original_name, file_path):
    """Insert a new form row and return its ID."""
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO forms (filename, original_name, file_path) VALUES (?, ?, ?)",
        (filename, original_name, file_path)
    )
    conn.commit()
    form_id = cursor.lastrowid
    conn.close()
    return form_id


def update_form_status(form_id, status, **kwargs):
    """Update a form's status and optionally set other fields."""
    conn = get_db()
    fields = ["status = ?"]
    values = [status]
    for key, value in kwargs.items():
        fields.append(f"{key} = ?")
        values.append(value)
    values.append(form_id)
    conn.execute(
        f"UPDATE forms SET {', '.join(fields)} WHERE id = ?", values
    )
    conn.commit()
    conn.close()


def save_form_fields(form_id, fields):
    """Save a list of identified form fields. Each dict needs: field_number, field_label."""
    conn = get_db()
    for f in fields:
        conn.execute(
            """INSERT INTO form_fields
               (form_id, field_number, field_label, field_type, page_number)
               VALUES (?, ?, ?, ?, ?)""",
            (form_id, f["field_number"], f["field_label"],
             f.get("field_type", "text"), f.get("page_number"))
        )
    conn.commit()
    conn.close()


def get_form(form_id):
    """Fetch a single form by ID."""
    conn = get_db()
    row = conn.execute("SELECT * FROM forms WHERE id = ?", (form_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_forms():
    """Fetch all forms, newest first."""
    conn = get_db()
    rows = conn.execute("SELECT * FROM forms ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_form_fields(form_id):
    """Fetch all fields for a given form, ordered by field_number."""
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM form_fields WHERE form_id = ? ORDER BY field_number",
        (form_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_fill_result(form_id, recording_id):
    """Create a new form fill result row and return its ID."""
    conn = get_db()
    cursor = conn.execute(
        "INSERT INTO form_fill_results (form_id, recording_id, status) VALUES (?, ?, 'filling')",
        (form_id, recording_id)
    )
    conn.commit()
    result_id = cursor.lastrowid
    conn.close()
    return result_id


def update_fill_result_status(result_id, status):
    """Update the status of a fill result."""
    conn = get_db()
    conn.execute("UPDATE form_fill_results SET status = ? WHERE id = ?", (status, result_id))
    conn.commit()
    conn.close()


def save_fill_answers(result_id, answers):
    """Save individual field answers for a fill result."""
    conn = get_db()
    for a in answers:
        conn.execute(
            """INSERT INTO form_fill_answers
               (result_id, field_id, answer, confidence, source_timestamp)
               VALUES (?, ?, ?, ?, ?)""",
            (result_id, a["field_id"], a["answer"],
             a.get("confidence", "found"), a.get("source_timestamp"))
        )
    conn.commit()
    conn.close()


def get_fill_result(result_id):
    """Fetch a fill result with its answers, form fields, and recording info."""
    conn = get_db()
    result = conn.execute(
        "SELECT * FROM form_fill_results WHERE id = ?", (result_id,)
    ).fetchone()
    if not result:
        conn.close()
        return None

    answers = conn.execute("""
        SELECT fa.*, ff.field_number, ff.field_label
        FROM form_fill_answers fa
        JOIN form_fields ff ON fa.field_id = ff.id
        WHERE fa.result_id = ?
        ORDER BY ff.field_number
    """, (result_id,)).fetchall()

    form = conn.execute(
        "SELECT original_name FROM forms WHERE id = ?", (result["form_id"],)
    ).fetchone()
    recording = conn.execute(
        "SELECT original_name FROM recordings WHERE id = ?", (result["recording_id"],)
    ).fetchone()
    conn.close()

    return {
        "result": dict(result),
        "answers": [dict(a) for a in answers],
        "form_name": form["original_name"] if form else "Unknown",
        "recording_name": recording["original_name"] if recording else "Unknown",
    }


def get_fill_results_for_form(form_id):
    """Fetch all fill results for a specific form."""
    conn = get_db()
    rows = conn.execute("""
        SELECT fr.*, r.original_name as recording_name
        FROM form_fill_results fr
        JOIN recordings r ON fr.recording_id = r.id
        WHERE fr.form_id = ?
        ORDER BY fr.created_at DESC
    """, (form_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]
