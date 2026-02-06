"""
Processing pipeline for the Knowledge Capture system.

This module handles the three-stage pipeline:
  1. TRANSCRIBE: Convert audio/video to text using OpenAI Whisper (local)
  2. SEGMENT:    Use Claude to break the transcript into procedural steps
  3. EXTRACT:    Use Claude to pull out structured metadata (tools, warnings, tips)

It also handles the optional form feature:
  - PDF text extraction and field identification
  - Auto-filling form fields using knowledge from processed recordings

Each stage updates the recording's status in the database so the frontend
can show progress to the user.
"""

import json
import whisper
import pdfplumber
import anthropic
from database import (
    update_recording_status,
    save_segments,
    save_metadata,
    get_recording,
    update_form_status,
    save_form_fields,
    get_form,
    get_form_fields,
    create_fill_result,
    update_fill_result_status,
    save_fill_answers,
    get_full_knowledge_context,
)
from config import ANTHROPIC_API_KEY, CLAUDE_MODEL, WHISPER_MODEL


# ---------------------------------------------------------------------------
# Initialize AI clients
# ---------------------------------------------------------------------------

# Whisper runs locally — no API key needed. The model is downloaded on first use.
whisper_model = None  # Lazy-loaded to avoid slow startup


def _get_whisper_model():
    """Load the Whisper model on first use (lazy initialization)."""
    global whisper_model
    if whisper_model is None:
        print(f"Loading Whisper model '{WHISPER_MODEL}'... (first time may download)")
        whisper_model = whisper.load_model(WHISPER_MODEL)
    return whisper_model


# Claude client for AI-powered segmentation and extraction
claude_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


# ---------------------------------------------------------------------------
# Stage 1: Transcription
# ---------------------------------------------------------------------------

def transcribe_audio(file_path):
    """
    Transcribe an audio or video file to text using Whisper.

    Returns a dict with:
      - text: the full transcript as a string
      - segments: list of timed segments from Whisper (word-level timing)

    Whisper handles video files directly — it extracts the audio track
    automatically via ffmpeg.
    """
    model = _get_whisper_model()
    result = model.transcribe(file_path, verbose=False)
    return {
        "text": result["text"].strip(),
        "segments": [
            {
                "start": seg["start"],
                "end": seg["end"],
                "text": seg["text"].strip(),
            }
            for seg in result["segments"]
        ]
    }


# ---------------------------------------------------------------------------
# Stage 2: Segmentation (Claude AI)
# ---------------------------------------------------------------------------

def segment_transcript(transcript_text, whisper_segments):
    """
    Use Claude to break a transcript into logical procedural steps.

    Takes the raw transcript and Whisper's timed segments, then asks Claude
    to identify distinct procedure steps. Claude returns structured JSON
    with step numbers, titles, descriptions, and approximate timestamps.
    """
    # Build a timestamped version of the transcript so Claude can
    # assign time references to each step it identifies.
    timestamped_lines = []
    for seg in whisper_segments:
        mins = int(seg["start"]) // 60
        secs = int(seg["start"]) % 60
        timestamped_lines.append(f"[{mins:02d}:{secs:02d}] {seg['text']}")
    timestamped_transcript = "\n".join(timestamped_lines)

    prompt = f"""Analyze this transcript from a recorded demonstration and break it into
clear procedural steps. The transcript includes timestamps.

TRANSCRIPT:
{timestamped_transcript}

Return your analysis as a JSON array. Each element should have:
- "step_number": sequential integer starting at 1
- "title": short descriptive title for this step (e.g., "Gather Required Tools")
- "description": 1-3 sentence description of what happens in this step
- "start_time": approximate start time in seconds (number)
- "end_time": approximate end time in seconds (number)

Identify logical breakpoints where the procedure moves to a new action or phase.
If the transcript is casual or contains filler, focus on the substantive procedural content.

Return ONLY the JSON array, no other text."""

    response = claude_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}]
    )

    # Parse Claude's response as JSON
    response_text = response.content[0].text.strip()
    # Handle case where Claude wraps the JSON in markdown code fences
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1]  # Remove first line
        response_text = response_text.rsplit("```", 1)[0]  # Remove last fence
        response_text = response_text.strip()

    segments = json.loads(response_text)
    return segments


# ---------------------------------------------------------------------------
# Stage 3: Metadata Extraction (Claude AI)
# ---------------------------------------------------------------------------

def extract_metadata(transcript_text, segments):
    """
    Use Claude to extract structured metadata from the transcript.

    Identifies:
      - tools: physical tools, software, equipment mentioned
      - actions: key actions or techniques performed
      - warnings: safety warnings, cautions, things to avoid
      - tips: expert tips, best practices, pro advice

    Each piece of metadata is tagged with which segment it relates to
    (if applicable) so we can link it to specific timestamps later.
    """
    # Build a summary of the segments for context
    segment_summary = "\n".join(
        f"Step {s['step_number']}: {s['title']} - {s['description']}"
        for s in segments
    )

    prompt = f"""Analyze this transcript and its procedural steps to extract structured metadata.

TRANSCRIPT:
{transcript_text}

PROCEDURAL STEPS:
{segment_summary}

Extract the following categories of information and return as a JSON object:

{{
  "tools": ["list of tools, equipment, or software mentioned"],
  "actions": ["list of key actions or techniques performed"],
  "warnings": ["list of safety warnings, cautions, or things to avoid"],
  "tips": ["list of expert tips, best practices, or helpful advice"]
}}

For each item, be specific and concise. Include the relevant step number
in parentheses if the item relates to a specific step, e.g.:
"Torque wrench (Step 3)" or "Always wear safety glasses (Step 1)"

If a category has no items, use an empty array.
Return ONLY the JSON object, no other text."""

    response = claude_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}]
    )

    response_text = response.content[0].text.strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1]
        response_text = response_text.rsplit("```", 1)[0]
        response_text = response_text.strip()

    metadata = json.loads(response_text)
    return metadata


# ---------------------------------------------------------------------------
# Full Pipeline Orchestrator
# ---------------------------------------------------------------------------

def process_recording(recording_id):
    """
    Run the full processing pipeline for a recording.

    This is the main entry point called by the API endpoint. It runs
    all three stages sequentially and updates the database at each step.

    Flow: uploaded → transcribing → processing → done (or → error)
    """
    recording = get_recording(recording_id)
    if not recording:
        raise ValueError(f"Recording {recording_id} not found")

    try:
        # --- Stage 1: Transcribe ---
        update_recording_status(recording_id, "transcribing")
        print(f"[Pipeline] Transcribing: {recording['original_name']}")

        transcription = transcribe_audio(recording["file_path"])
        transcript_text = transcription["text"]
        whisper_segments = transcription["segments"]

        # Save transcript to database
        update_recording_status(
            recording_id, "processing",
            transcript=transcript_text,
            duration_seconds=whisper_segments[-1]["end"] if whisper_segments else 0
        )
        print(f"[Pipeline] Transcription complete. Length: {len(transcript_text)} chars")

        # --- Stage 2: Segment into procedural steps ---
        print(f"[Pipeline] Segmenting into procedural steps...")
        segments = segment_transcript(transcript_text, whisper_segments)
        segment_ids = save_segments(recording_id, segments)
        print(f"[Pipeline] Found {len(segments)} procedural steps")

        # --- Stage 3: Extract metadata ---
        print(f"[Pipeline] Extracting metadata...")
        metadata = extract_metadata(transcript_text, segments)

        # Flatten the metadata dict into individual records for storage
        metadata_items = []
        for meta_type, items in metadata.items():
            for item in items:
                metadata_items.append({
                    "meta_type": meta_type,
                    "content": item,
                    "segment_id": None,  # Could be linked if we parse step refs
                })
        save_metadata(recording_id, metadata_items)
        print(f"[Pipeline] Extracted {len(metadata_items)} metadata items")

        # --- Done ---
        update_recording_status(recording_id, "done", processed_at="datetime('now')")
        print(f"[Pipeline] Processing complete for recording {recording_id}")
        return True

    except Exception as e:
        # Mark as error so the frontend can show what went wrong
        update_recording_status(recording_id, "error")
        print(f"[Pipeline] ERROR processing recording {recording_id}: {e}")
        raise


# ---------------------------------------------------------------------------
# AI-Powered Question Answering
# ---------------------------------------------------------------------------

def answer_question(question, knowledge_context):
    """
    Use Claude to answer a natural language question using the stored knowledge.

    Takes the user's question and the full knowledge context (transcripts,
    segments, metadata from all processed recordings) and returns a
    helpful answer with timestamp references.
    """
    if not knowledge_context.strip():
        return {
            "answer": "No recordings have been processed yet. Upload and process "
                      "a recording first, then ask questions about it.",
            "sources": []
        }

    prompt = f"""You are a helpful assistant for a knowledge capture system. Users have
recorded demonstrations of procedures, and the system has processed them
into transcripts, procedural steps, and extracted metadata.

Use the following knowledge base to answer the user's question. Be specific
and reference timestamps when available (format: [MM:SS]). If the knowledge
base doesn't contain enough information to answer, say so honestly.

KNOWLEDGE BASE:
{knowledge_context}

USER QUESTION: {question}

Respond in this JSON format:
{{
  "answer": "Your detailed answer here, with [MM:SS] timestamp references where relevant",
  "sources": [
    {{
      "recording": "name of the source recording",
      "timestamp": "MM:SS",
      "detail": "brief description of what's at this timestamp"
    }}
  ]
}}

Return ONLY the JSON object."""

    response = claude_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2048,
        messages=[{"role": "user", "content": prompt}]
    )

    response_text = response.content[0].text.strip()
    if response_text.startswith("```"):
        response_text = response_text.split("\n", 1)[1]
        response_text = response_text.rsplit("```", 1)[0]
        response_text = response_text.strip()

    result = json.loads(response_text)
    return result


# ---------------------------------------------------------------------------
# PDF Form Processing
# ---------------------------------------------------------------------------

def extract_pdf_text(file_path):
    """
    Extract text content from a PDF file using pdfplumber.

    Handles both fillable PDFs (with AcroForm fields) and plain-text PDFs.
    Returns a dict with:
      - text: the full extracted text
      - pages: list of per-page text
      - form_fields_detected: list of AcroForm field names (if fillable PDF)
    """
    pages = []
    form_fields_detected = []

    with pdfplumber.open(file_path) as pdf:
        for i, page in enumerate(pdf.pages):
            page_text = page.extract_text() or ""
            pages.append({"page_number": i + 1, "text": page_text})

            # Check for fillable PDF form fields (AcroForm annotations)
            if page.annots:
                for annot in page.annots:
                    data = annot.get("data", {})
                    if data.get("FT"):  # FT = Field Type in PDF spec
                        field_name = data.get("T", "")
                        if field_name:
                            form_fields_detected.append({
                                "name": field_name,
                                "page_number": i + 1,
                            })

    full_text = "\n\n".join(p["text"] for p in pages)
    return {
        "text": full_text,
        "pages": pages,
        "form_fields_detected": form_fields_detected,
    }


def parse_form_fields(form_id):
    """
    Parse a PDF form to identify its fields/questions.

    Uses pdfplumber for text extraction, then Claude to intelligently
    identify what fields exist in the document. Handles both fillable
    PDFs and plain-text forms with blank lines or underscores.
    """
    form = get_form(form_id)
    if not form:
        raise ValueError(f"Form {form_id} not found")

    try:
        update_form_status(form_id, "parsing")

        # Step 1: Extract text from PDF
        pdf_data = extract_pdf_text(form["file_path"])
        raw_text = pdf_data["text"]

        if not raw_text.strip():
            update_form_status(form_id, "error")
            raise ValueError("Could not extract any text from the PDF")

        # Step 2: Use Claude to identify form fields
        # If pdfplumber found AcroForm fields, include that as a hint
        acroform_hint = ""
        if pdf_data["form_fields_detected"]:
            field_names = [f["name"] for f in pdf_data["form_fields_detected"]]
            acroform_hint = (
                f"\n\nNote: This appears to be a fillable PDF. "
                f"Detected field names: {', '.join(field_names)}"
            )

        prompt = f"""Analyze this document text extracted from a PDF form. Identify all fields,
questions, or blanks that need to be filled in.

DOCUMENT TEXT:
{raw_text}
{acroform_hint}

Return a JSON array of the fields found, in the order they appear. Each element should have:
- "field_number": sequential integer starting at 1
- "field_label": the question or field label (e.g., "Inspector Name", "Equipment Pressure (PSI)", "Date of Inspection")
- "field_type": one of "text", "number", "date", "checkbox", "signature" (best guess)
- "page_number": which page number it appears on (if determinable, otherwise null)

Look for:
- Explicit form fields and labels
- Lines ending with colons, underscores, or blank spaces meant to be filled
- Questions that expect answers
- Checkbox items or yes/no fields
- Header fields like Name, Date, ID numbers

Return ONLY the JSON array, no other text."""

        response = claude_client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}]
        )

        response_text = response.content[0].text.strip()
        if response_text.startswith("```"):
            response_text = response_text.split("\n", 1)[1]
            response_text = response_text.rsplit("```", 1)[0]
            response_text = response_text.strip()

        fields = json.loads(response_text)

        # Step 3: Save to database
        save_form_fields(form_id, fields)
        update_form_status(form_id, "parsed", raw_text=raw_text, field_count=len(fields))

        print(f"[FormParse] Parsed form {form_id}: found {len(fields)} fields")
        return fields

    except Exception as e:
        update_form_status(form_id, "error")
        print(f"[FormParse] ERROR parsing form {form_id}: {e}")
        raise


def fill_form_from_recording(form_id, recording_id):
    """
    Auto-fill a form's fields using knowledge extracted from a recording.

    Creates a fill result, sends the form fields + recording knowledge to
    Claude, and saves the AI-generated answers with confidence levels and
    timestamp references.
    """
    form = get_form(form_id)
    recording = get_recording(recording_id)

    if not form:
        raise ValueError(f"Form {form_id} not found")
    if not recording:
        raise ValueError(f"Recording {recording_id} not found")
    if form["status"] != "parsed":
        raise ValueError(f"Form must be parsed first (current status: {form['status']})")
    if recording["status"] != "done":
        raise ValueError(f"Recording must be processed first (current status: {recording['status']})")

    # Create a fill result record
    result_id = create_fill_result(form_id, recording_id)

    try:
        # Get the form fields
        fields = get_form_fields(form_id)
        if not fields:
            raise ValueError("Form has no parsed fields")

        # Build the field list for the prompt
        field_list = "\n".join(
            f"{f['field_number']}. {f['field_label']} (type: {f['field_type']})"
            for f in fields
        )

        # Get full knowledge context from all processed recordings
        knowledge_context = get_full_knowledge_context()

        prompt = f"""You are helping auto-fill a form using knowledge captured from recorded demonstrations.

FORM FIELDS TO FILL:
{field_list}

KNOWLEDGE BASE (from recorded demonstrations):
{knowledge_context}

For each form field, provide the best answer based on the knowledge base.

Return a JSON array with one entry per field, in order. Each entry should have:
- "field_number": the field number
- "answer": the answer based on the recording
- "confidence": "found" if explicitly stated, "inferred" if reasonably deduced, "not_found" if not mentioned
- "source_timestamp": "MM:SS" reference if applicable, or null

For "not_found" fields, set answer to "[Not mentioned in recording]".
Include timestamp references (MM:SS) when you can identify where the information appears.

Return ONLY the JSON array, no other text."""

        response = claude_client.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=4096,
            messages=[{"role": "user", "content": prompt}]
        )

        response_text = response.content[0].text.strip()
        if response_text.startswith("```"):
            response_text = response_text.split("\n", 1)[1]
            response_text = response_text.rsplit("```", 1)[0]
            response_text = response_text.strip()

        fill_answers = json.loads(response_text)

        # Map field_number to field_id for database storage
        field_map = {f["field_number"]: f["id"] for f in fields}
        db_answers = []
        for ans in fill_answers:
            field_id = field_map.get(ans["field_number"])
            if field_id:
                db_answers.append({
                    "field_id": field_id,
                    "answer": ans["answer"],
                    "confidence": ans.get("confidence", "found"),
                    "source_timestamp": ans.get("source_timestamp"),
                })

        save_fill_answers(result_id, db_answers)
        update_fill_result_status(result_id, "done")

        print(f"[FormFill] Filled form {form_id} from recording {recording_id}: "
              f"{len(db_answers)} answers")
        return result_id

    except Exception as e:
        update_fill_result_status(result_id, "error")
        print(f"[FormFill] ERROR filling form {form_id}: {e}")
        raise
