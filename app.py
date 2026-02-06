"""
Main Flask application for the AI-Assisted Knowledge Capture system.

API Endpoints:
  GET  /                    → Serve the web interface
  POST /api/upload          → Upload a media file
  POST /api/process/<id>    → Start processing a recording
  GET  /api/status/<id>     → Check processing status
  GET  /api/recordings      → List all recordings
  GET  /api/recording/<id>  → Get full details for one recording
  POST /api/query           → Ask a natural language question
  POST /api/form/upload     → Upload a PDF form
  GET  /api/forms           → List all uploaded forms
  GET  /api/form/<id>       → Get form details with parsed fields
  POST /api/form/fill       → Auto-fill a form from a recording
  GET  /api/form/result/<id>→ Get fill results
"""

import os
import uuid
import threading
from flask import Flask, request, jsonify, render_template
from werkzeug.utils import secure_filename

from config import UPLOAD_FOLDER, ALLOWED_EXTENSIONS, ALLOWED_FORM_EXTENSIONS, MAX_CONTENT_LENGTH
from database import (
    init_db,
    create_recording,
    get_recording,
    get_all_recordings,
    get_full_knowledge_context,
    search_knowledge,
    create_form,
    get_form,
    get_all_forms,
    get_form_fields,
    get_fill_result,
    get_fill_results_for_form,
)
from processing import process_recording, answer_question, parse_form_fields, fill_form_from_recording

# ---------------------------------------------------------------------------
# App Setup
# ---------------------------------------------------------------------------

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH

# Make sure the upload directory exists
os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def allowed_file(filename):
    """Check if the uploaded file has an allowed extension."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def allowed_form_file(filename):
    """Check if the uploaded file has an allowed form extension."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_FORM_EXTENSIONS


# ---------------------------------------------------------------------------
# Web Interface
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Serve the single-page web interface."""
    return render_template("index.html")


# ---------------------------------------------------------------------------
# API: Upload
# ---------------------------------------------------------------------------

@app.route("/api/upload", methods=["POST"])
def upload_file():
    """
    Handle media file uploads.

    Saves the file to disk with a unique name (to avoid collisions),
    creates a database record, and returns the recording ID.
    """
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400

    if not allowed_file(file.filename):
        return jsonify({
            "error": f"File type not allowed. Supported: {', '.join(ALLOWED_EXTENSIONS)}"
        }), 400

    # Generate a unique filename to prevent overwriting
    original_name = secure_filename(file.filename)
    ext = original_name.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    file_path = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)

    # Save to disk
    file.save(file_path)

    # Create database record
    recording_id = create_recording(unique_name, original_name, file_path)

    return jsonify({
        "message": "File uploaded successfully",
        "recording_id": recording_id,
        "filename": original_name,
    }), 201


# ---------------------------------------------------------------------------
# API: Process
# ---------------------------------------------------------------------------

@app.route("/api/process/<int:recording_id>", methods=["POST"])
def start_processing(recording_id):
    """
    Kick off the processing pipeline for a recording.

    Processing runs in a background thread so this endpoint returns
    immediately. The frontend polls /api/status/<id> to track progress.
    """
    recording = get_recording(recording_id)
    if not recording:
        return jsonify({"error": "Recording not found"}), 404

    if recording["status"] not in ("uploaded", "error"):
        return jsonify({
            "error": f"Recording is already {recording['status']}"
        }), 400

    # Run processing in a background thread so the HTTP request doesn't block
    thread = threading.Thread(
        target=process_recording,
        args=(recording_id,),
        daemon=True,  # Thread dies when the main process exits
    )
    thread.start()

    return jsonify({
        "message": "Processing started",
        "recording_id": recording_id,
    })


# ---------------------------------------------------------------------------
# API: Status & Details
# ---------------------------------------------------------------------------

@app.route("/api/status/<int:recording_id>")
def get_status(recording_id):
    """Return the current processing status of a recording."""
    recording = get_recording(recording_id)
    if not recording:
        return jsonify({"error": "Recording not found"}), 404

    return jsonify({
        "recording_id": recording_id,
        "status": recording["status"],
        "filename": recording["original_name"],
    })


@app.route("/api/recordings")
def list_recordings():
    """Return a list of all recordings with their status."""
    recordings = get_all_recordings()
    return jsonify(recordings)


@app.route("/api/recording/<int:recording_id>")
def get_recording_detail(recording_id):
    """
    Return full details for a recording, including its segments and metadata.

    This is used by the frontend to display the processed results.
    """
    from database import get_db

    recording = get_recording(recording_id)
    if not recording:
        return jsonify({"error": "Recording not found"}), 404

    conn = get_db()

    # Fetch segments (procedural steps)
    segments = conn.execute(
        "SELECT * FROM segments WHERE recording_id = ? ORDER BY step_number",
        (recording_id,)
    ).fetchall()

    # Fetch metadata
    metadata = conn.execute(
        "SELECT * FROM metadata WHERE recording_id = ? ORDER BY meta_type",
        (recording_id,)
    ).fetchall()

    conn.close()

    return jsonify({
        "recording": recording,
        "segments": [dict(s) for s in segments],
        "metadata": [dict(m) for m in metadata],
    })


# ---------------------------------------------------------------------------
# API: Query
# ---------------------------------------------------------------------------

@app.route("/api/query", methods=["POST"])
def query_knowledge():
    """
    Answer a natural language question using the captured knowledge.

    Pulls all processed knowledge from the database, sends it to Claude
    as context along with the user's question, and returns the AI's answer
    with timestamp references.
    """
    data = request.get_json()
    if not data or "question" not in data:
        return jsonify({"error": "No question provided"}), 400

    question = data["question"].strip()
    if not question:
        return jsonify({"error": "Question cannot be empty"}), 400

    # Get all stored knowledge as context for the AI
    knowledge_context = get_full_knowledge_context()

    # Ask Claude to answer the question using the knowledge context
    try:
        result = answer_question(question, knowledge_context)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": f"Failed to process question: {str(e)}"}), 500


# ---------------------------------------------------------------------------
# API: Forms (optional PDF form upload and auto-fill)
# ---------------------------------------------------------------------------

@app.route("/api/form/upload", methods=["POST"])
def upload_form():
    """
    Handle PDF form uploads.

    Saves the file, creates a database record, and immediately starts
    parsing in a background thread (parsing is fast — just text extraction
    plus one Claude call).
    """
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400

    if not allowed_form_file(file.filename):
        return jsonify({"error": "Only PDF files are supported for forms"}), 400

    original_name = secure_filename(file.filename)
    unique_name = f"{uuid.uuid4().hex}.pdf"
    file_path = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)
    file.save(file_path)

    form_id = create_form(unique_name, original_name, file_path)

    # Parse immediately in a background thread
    thread = threading.Thread(
        target=parse_form_fields,
        args=(form_id,),
        daemon=True,
    )
    thread.start()

    return jsonify({
        "message": "Form uploaded and parsing started",
        "form_id": form_id,
        "filename": original_name,
    }), 201


@app.route("/api/forms")
def list_forms():
    """Return a list of all uploaded forms with their status."""
    forms = get_all_forms()
    return jsonify(forms)


@app.route("/api/form/<int:form_id>")
def get_form_detail(form_id):
    """Return full details for a form, including its parsed fields."""
    form = get_form(form_id)
    if not form:
        return jsonify({"error": "Form not found"}), 404

    fields = get_form_fields(form_id)
    fill_results = get_fill_results_for_form(form_id)

    return jsonify({
        "form": form,
        "fields": fields,
        "fill_results": fill_results,
    })


@app.route("/api/form/fill", methods=["POST"])
def fill_form():
    """
    Auto-fill a form using knowledge from a recording.

    Expects JSON body: {"form_id": int, "recording_id": int}
    Runs synchronously since the Claude call typically takes 3-10 seconds.
    """
    data = request.get_json()
    if not data or "form_id" not in data or "recording_id" not in data:
        return jsonify({"error": "Must provide form_id and recording_id"}), 400

    form_id = data["form_id"]
    recording_id = data["recording_id"]

    # Validate both exist and are ready
    form = get_form(form_id)
    if not form:
        return jsonify({"error": "Form not found"}), 404
    if form["status"] != "parsed":
        return jsonify({"error": f"Form is not ready (status: {form['status']})"}), 400

    recording = get_recording(recording_id)
    if not recording:
        return jsonify({"error": "Recording not found"}), 404
    if recording["status"] != "done":
        return jsonify({"error": f"Recording is not processed (status: {recording['status']})"}), 400

    try:
        result_id = fill_form_from_recording(form_id, recording_id)
        return jsonify({
            "message": "Form filled successfully",
            "result_id": result_id,
        })
    except Exception as e:
        return jsonify({"error": f"Failed to fill form: {str(e)}"}), 500


@app.route("/api/form/result/<int:result_id>")
def get_fill_result_detail(result_id):
    """Return the filled form results with all answers."""
    result = get_fill_result(result_id)
    if not result:
        return jsonify({"error": "Fill result not found"}), 404
    return jsonify(result)


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Initialize the database on first run
    init_db()
    print("Knowledge Capture System starting...")
    print("Open http://localhost:5001 in your browser")
    app.run(debug=True, port=5001)
