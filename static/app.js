/**
 * Frontend JavaScript for the Knowledge Capture System.
 *
 * Handles:
 *  - File upload via drag-and-drop or file picker
 *  - Processing trigger and status polling
 *  - Recording detail display
 *  - Natural language query submission and answer display
 */

// ============================================================
// Upload Handling
// ============================================================

const dropZone = document.getElementById("drop-zone");
const fileInput = document.getElementById("file-input");
const uploadProgress = document.getElementById("upload-progress");
const progressFill = document.getElementById("progress-fill");
const uploadStatus = document.getElementById("upload-status");

// Click on drop zone opens file picker
dropZone.addEventListener("click", () => fileInput.click());

// Drag-and-drop visual feedback
dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
});

dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drag-over");
});

dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    const files = e.dataTransfer.files;
    if (files.length > 0) {
        uploadFile(files[0]);
    }
});

// File picker selection
fileInput.addEventListener("change", () => {
    if (fileInput.files.length > 0) {
        uploadFile(fileInput.files[0]);
    }
});

/**
 * Upload a file to the server via the /api/upload endpoint.
 * Shows a progress bar during upload.
 */
function uploadFile(file) {
    const formData = new FormData();
    formData.append("file", file);

    // Show progress UI
    uploadProgress.hidden = false;
    progressFill.style.width = "0%";
    uploadStatus.textContent = `Uploading ${file.name}...`;

    const xhr = new XMLHttpRequest();

    // Track upload progress for the progress bar
    xhr.upload.addEventListener("progress", (e) => {
        if (e.lengthComputable) {
            const pct = Math.round((e.loaded / e.total) * 100);
            progressFill.style.width = pct + "%";
            uploadStatus.textContent = `Uploading ${file.name}... ${pct}%`;
        }
    });

    xhr.addEventListener("load", () => {
        if (xhr.status === 201) {
            const data = JSON.parse(xhr.responseText);
            uploadStatus.textContent = `Uploaded "${data.filename}" successfully.`;
            progressFill.style.width = "100%";
            // Refresh the recordings list
            loadRecordings();
        } else {
            const data = JSON.parse(xhr.responseText);
            uploadStatus.textContent = `Error: ${data.error}`;
            progressFill.style.width = "0%";
        }
    });

    xhr.addEventListener("error", () => {
        uploadStatus.textContent = "Upload failed. Check your connection.";
    });

    xhr.open("POST", "/api/upload");
    xhr.send(formData);
}


// ============================================================
// Recordings List
// ============================================================

/**
 * Fetch all recordings from the server and render the list.
 * Called on page load and after uploads.
 */
function loadRecordings() {
    fetch("/api/recordings")
        .then((res) => res.json())
        .then((recordings) => {
            const container = document.getElementById("recordings-list");

            if (recordings.length === 0) {
                container.innerHTML = '<p class="empty-state">No recordings yet. Upload a file to get started.</p>';
                return;
            }

            container.innerHTML = recordings.map((rec) => `
                <div class="recording-item">
                    <div class="recording-info">
                        <div class="recording-name">${escapeHtml(rec.original_name)}</div>
                        <div class="recording-status status-${rec.status}">
                            ${getStatusDisplay(rec.status)}
                        </div>
                    </div>
                    <div class="recording-actions">
                        ${getActionButtons(rec)}
                    </div>
                </div>
            `).join("");
        })
        .catch((err) => {
            console.error("Failed to load recordings:", err);
        });
}

/**
 * Return a human-readable status string with optional spinner.
 */
function getStatusDisplay(status) {
    const labels = {
        uploaded: "Ready to process",
        transcribing: '<span class="spinner"></span> Transcribing audio...',
        processing: '<span class="spinner"></span> Extracting knowledge...',
        done: "Processed",
        error: "Error — click Process to retry",
    };
    return labels[status] || status;
}

/**
 * Return the appropriate action buttons based on recording status.
 */
function getActionButtons(rec) {
    const buttons = [];

    // Show "Process" button if the recording hasn't been processed yet
    if (rec.status === "uploaded" || rec.status === "error") {
        buttons.push(
            `<button class="btn btn-primary" onclick="startProcessing(${rec.id})">Process</button>`
        );
    }

    // Show "View" button if processing is done
    if (rec.status === "done") {
        buttons.push(
            `<button class="btn btn-secondary" onclick="viewRecording(${rec.id})">View Details</button>`
        );
    }

    return buttons.join("");
}


// ============================================================
// Processing
// ============================================================

// Track which recordings are currently being polled for status
const pollingIntervals = {};

/**
 * Start processing a recording. Sends a POST to trigger the pipeline,
 * then polls for status updates until processing completes.
 */
function startProcessing(recordingId) {
    fetch(`/api/process/${recordingId}`, { method: "POST" })
        .then((res) => res.json())
        .then((data) => {
            if (data.error) {
                alert(data.error);
                return;
            }
            // Start polling for status updates
            pollStatus(recordingId);
            loadRecordings();
        })
        .catch((err) => {
            console.error("Failed to start processing:", err);
            alert("Failed to start processing. Check the console for details.");
        });
}

/**
 * Poll the server for a recording's processing status every 2 seconds.
 * Stops polling when status reaches "done" or "error".
 */
function pollStatus(recordingId) {
    // Avoid duplicate polling
    if (pollingIntervals[recordingId]) return;

    pollingIntervals[recordingId] = setInterval(() => {
        fetch(`/api/status/${recordingId}`)
            .then((res) => res.json())
            .then((data) => {
                // Refresh the list to show updated status
                loadRecordings();

                // Stop polling when processing is complete
                if (data.status === "done" || data.status === "error") {
                    clearInterval(pollingIntervals[recordingId]);
                    delete pollingIntervals[recordingId];
                }
            })
            .catch(() => {
                clearInterval(pollingIntervals[recordingId]);
                delete pollingIntervals[recordingId];
            });
    }, 2000);
}


// ============================================================
// Recording Detail View
// ============================================================

/**
 * Fetch and display full details for a processed recording.
 * Shows transcript, procedural steps, and extracted metadata.
 */
function viewRecording(recordingId) {
    fetch(`/api/recording/${recordingId}`)
        .then((res) => res.json())
        .then((data) => {
            const section = document.getElementById("detail-section");
            const title = document.getElementById("detail-title");
            const content = document.getElementById("detail-content");

            title.textContent = `Details: ${data.recording.original_name}`;

            let html = "";

            // Procedural Steps
            if (data.segments.length > 0) {
                html += "<h3>Procedural Steps</h3>";
                html += data.segments.map((seg) => `
                    <div class="step-item">
                        <div class="step-title">Step ${seg.step_number}: ${escapeHtml(seg.title)}</div>
                        <div class="step-description">${escapeHtml(seg.description)}</div>
                        <div class="step-time">
                            <span class="timestamp">${formatTime(seg.start_time)}</span>
                            ${seg.end_time ? ` - <span class="timestamp">${formatTime(seg.end_time)}</span>` : ""}
                        </div>
                    </div>
                `).join("");
            }

            // Extracted Metadata (grouped by type)
            if (data.metadata.length > 0) {
                html += "<h3>Extracted Information</h3>";

                // Group metadata by type
                const grouped = {};
                data.metadata.forEach((m) => {
                    if (!grouped[m.meta_type]) grouped[m.meta_type] = [];
                    grouped[m.meta_type].push(m.content);
                });

                for (const [type, items] of Object.entries(grouped)) {
                    html += `
                        <div class="meta-group">
                            <div class="meta-type">${escapeHtml(type)}</div>
                            ${items.map((item) => `<div class="meta-item">${escapeHtml(item)}</div>`).join("")}
                        </div>
                    `;
                }
            }

            // Transcript
            if (data.recording.transcript) {
                html += "<h3>Full Transcript</h3>";
                html += `<div class="transcript-text">${escapeHtml(data.recording.transcript)}</div>`;
            }

            content.innerHTML = html;
            section.hidden = false;

            // Scroll to detail section
            section.scrollIntoView({ behavior: "smooth" });
        })
        .catch((err) => {
            console.error("Failed to load recording details:", err);
        });
}

/**
 * Hide the detail section and scroll back to the recordings list.
 */
function hideDetail() {
    document.getElementById("detail-section").hidden = true;
    document.getElementById("recordings-section").scrollIntoView({ behavior: "smooth" });
}


// ============================================================
// Query / Q&A
// ============================================================

const questionInput = document.getElementById("question-input");

// Allow pressing Enter to submit a question
questionInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") askQuestion();
});

/**
 * Send a natural language question to the server and display the answer.
 */
function askQuestion() {
    const question = questionInput.value.trim();
    if (!question) return;

    const answerArea = document.getElementById("answer-area");
    const answerText = document.getElementById("answer-text");
    const answerSources = document.getElementById("answer-sources");
    const askBtn = document.getElementById("ask-btn");

    // Show loading state
    answerArea.hidden = false;
    answerText.innerHTML = '<span class="spinner"></span> Searching knowledge base...';
    answerSources.innerHTML = "";
    askBtn.disabled = true;

    fetch("/api/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
    })
        .then((res) => res.json())
        .then((data) => {
            askBtn.disabled = false;

            if (data.error) {
                answerText.textContent = `Error: ${data.error}`;
                return;
            }

            // Display the answer
            answerText.textContent = data.answer;

            // Display source references with timestamps
            if (data.sources && data.sources.length > 0) {
                answerSources.innerHTML = "<h4>Sources</h4>" +
                    data.sources.map((src) => `
                        <div class="source-item">
                            <strong>${escapeHtml(src.recording)}</strong>
                            at <span class="timestamp">${escapeHtml(src.timestamp)}</span>
                            — ${escapeHtml(src.detail)}
                        </div>
                    `).join("");
            }
        })
        .catch((err) => {
            askBtn.disabled = false;
            answerText.textContent = "Failed to get answer. Check if the server is running.";
            console.error("Query error:", err);
        });
}


// ============================================================
// Forms Upload & Fill
// ============================================================

const formDropZone = document.getElementById("form-drop-zone");
const formFileInput = document.getElementById("form-file-input");

// Click on form drop zone opens file picker
formDropZone.addEventListener("click", () => formFileInput.click());

// Drag-and-drop for forms (same pattern as recording upload)
formDropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    formDropZone.classList.add("drag-over");
});

formDropZone.addEventListener("dragleave", () => {
    formDropZone.classList.remove("drag-over");
});

formDropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    formDropZone.classList.remove("drag-over");
    const files = e.dataTransfer.files;
    if (files.length > 0) uploadForm(files[0]);
});

formFileInput.addEventListener("change", () => {
    if (formFileInput.files.length > 0) uploadForm(formFileInput.files[0]);
});

/**
 * Upload a PDF form to the server.
 * Parsing starts automatically on the backend.
 */
function uploadForm(file) {
    const statusEl = document.getElementById("form-upload-status");
    statusEl.hidden = false;
    statusEl.textContent = `Uploading ${file.name}...`;

    const formData = new FormData();
    formData.append("file", file);

    fetch("/api/form/upload", { method: "POST", body: formData })
        .then((res) => res.json())
        .then((data) => {
            if (data.error) {
                statusEl.textContent = `Error: ${data.error}`;
            } else {
                statusEl.textContent = `"${data.filename}" uploaded. Parsing fields...`;
                // Poll until parsing is done, then refresh the list
                pollFormStatus(data.form_id);
            }
        })
        .catch(() => {
            statusEl.textContent = "Upload failed.";
        });
}

/**
 * Poll a form's status until it reaches "parsed" or "error".
 */
function pollFormStatus(formId) {
    const interval = setInterval(() => {
        fetch(`/api/form/${formId}`)
            .then((res) => res.json())
            .then((data) => {
                if (data.form.status === "parsed" || data.form.status === "error") {
                    clearInterval(interval);
                    loadForms();
                    const statusEl = document.getElementById("form-upload-status");
                    if (data.form.status === "parsed") {
                        statusEl.textContent = `Parsed ${data.form.field_count} fields.`;
                    } else {
                        statusEl.textContent = "Error parsing form.";
                    }
                }
            })
            .catch(() => clearInterval(interval));
    }, 2000);
}

/**
 * Fetch and display all uploaded forms.
 */
function loadForms() {
    fetch("/api/forms")
        .then((res) => res.json())
        .then((forms) => {
            const container = document.getElementById("forms-list");
            if (forms.length === 0) {
                container.innerHTML = '<p class="empty-state">No forms uploaded.</p>';
                return;
            }
            container.innerHTML = forms.map((form) => `
                <div class="recording-item">
                    <div class="recording-info">
                        <div class="recording-name">${escapeHtml(form.original_name)}</div>
                        <div class="recording-status status-${form.status}">
                            ${getFormStatusDisplay(form.status, form.field_count)}
                        </div>
                    </div>
                    <div class="recording-actions">
                        ${form.status === "parsed"
                            ? `<button class="btn btn-primary" onclick="showFillDialog(${form.id})">Fill from Recording</button>
                               <button class="btn btn-secondary" onclick="viewFormFields(${form.id})">View Fields</button>`
                            : ""}
                    </div>
                </div>
            `).join("");
        })
        .catch((err) => console.error("Failed to load forms:", err));
}

/**
 * Return a human-readable form status display.
 */
function getFormStatusDisplay(status, fieldCount) {
    const labels = {
        uploaded: "Uploading...",
        parsing: '<span class="spinner"></span> Parsing fields...',
        parsed: `${fieldCount} fields identified`,
        error: "Error parsing form",
    };
    return labels[status] || status;
}

/**
 * Show a selection dialog so the user can pick which recording
 * to use for auto-filling the form.
 */
function showFillDialog(formId) {
    fetch("/api/recordings")
        .then((res) => res.json())
        .then((recordings) => {
            const doneRecordings = recordings.filter((r) => r.status === "done");
            if (doneRecordings.length === 0) {
                alert("No processed recordings available. Process a recording first.");
                return;
            }

            const section = document.getElementById("fill-section");
            const content = document.getElementById("fill-content");
            const title = document.getElementById("fill-title");

            title.textContent = "Select Recording to Fill Form";
            content.innerHTML = `
                <p>Choose which recording's knowledge to use for auto-filling:</p>
                <div>
                    ${doneRecordings.map((rec) => `
                        <div class="recording-item recording-selectable"
                             onclick="executeFill(${formId}, ${rec.id})">
                            <div class="recording-info">
                                <div class="recording-name">${escapeHtml(rec.original_name)}</div>
                            </div>
                            <div class="recording-actions">
                                <button class="btn btn-primary">Use This Recording</button>
                            </div>
                        </div>
                    `).join("")}
                </div>
            `;

            section.hidden = false;
            section.scrollIntoView({ behavior: "smooth" });
        });
}

/**
 * Execute the form fill: send form_id + recording_id to the server,
 * wait for Claude to generate answers, then display results.
 */
function executeFill(formId, recordingId) {
    const content = document.getElementById("fill-content");
    const title = document.getElementById("fill-title");

    title.textContent = "Filling Form...";
    content.innerHTML = '<p><span class="spinner"></span> AI is analyzing the recording and filling form fields...</p>';

    fetch("/api/form/fill", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ form_id: formId, recording_id: recordingId }),
    })
        .then((res) => res.json())
        .then((data) => {
            if (data.error) {
                content.innerHTML = `<p class="error-text">Error: ${escapeHtml(data.error)}</p>`;
                return;
            }
            // Load and display results
            viewFillResult(data.result_id);
        })
        .catch((err) => {
            content.innerHTML = '<p class="error-text">Failed to fill form. Check console.</p>';
            console.error("Fill error:", err);
        });
}

/**
 * Fetch and display form fill results as a numbered list with
 * color-coded confidence badges and timestamp references.
 */
function viewFillResult(resultId) {
    fetch(`/api/form/result/${resultId}`)
        .then((res) => res.json())
        .then((data) => {
            const section = document.getElementById("fill-section");
            const title = document.getElementById("fill-title");
            const content = document.getElementById("fill-content");

            title.textContent = `Form Fill: ${escapeHtml(data.form_name)}`;

            let html = `<p class="fill-source">Source recording: <strong>${escapeHtml(data.recording_name)}</strong></p>`;
            html += '<div class="fill-results-list">';

            data.answers.forEach((ans) => {
                const confidenceClass = `confidence-${ans.confidence}`;
                const timestamp = ans.source_timestamp
                    ? ` <span class="timestamp">${escapeHtml(ans.source_timestamp)}</span>`
                    : "";

                html += `
                    <div class="fill-result-item ${confidenceClass}">
                        <div class="fill-field-number">${ans.field_number}.</div>
                        <div class="fill-field-content">
                            <div class="fill-field-label">${escapeHtml(ans.field_label)}</div>
                            <div class="fill-field-answer">${escapeHtml(ans.answer)}${timestamp}</div>
                        </div>
                        <div class="fill-confidence-badge">${ans.confidence}</div>
                    </div>
                `;
            });

            html += "</div>";
            content.innerHTML = html;
            section.hidden = false;
            section.scrollIntoView({ behavior: "smooth" });
        })
        .catch((err) => console.error("Failed to load fill results:", err));
}

/**
 * View the parsed fields of a form (without filling).
 * Also shows previous fill results if any exist.
 */
function viewFormFields(formId) {
    fetch(`/api/form/${formId}`)
        .then((res) => res.json())
        .then((data) => {
            const section = document.getElementById("fill-section");
            const title = document.getElementById("fill-title");
            const content = document.getElementById("fill-content");

            title.textContent = `Form Fields: ${escapeHtml(data.form.original_name)}`;

            let html = `<p>${data.fields.length} fields identified:</p><div class="fill-results-list">`;
            data.fields.forEach((f) => {
                html += `
                    <div class="fill-result-item">
                        <div class="fill-field-number">${f.field_number}.</div>
                        <div class="fill-field-content">
                            <div class="fill-field-label">${escapeHtml(f.field_label)}</div>
                            <div class="fill-field-type">Type: ${escapeHtml(f.field_type)}</div>
                        </div>
                    </div>
                `;
            });
            html += "</div>";

            // Show fill history if any
            if (data.fill_results.length > 0) {
                html += "<h3>Previous Fill Results</h3>";
                data.fill_results.forEach((r) => {
                    html += `
                        <div class="recording-item">
                            <div class="recording-info">
                                <div class="recording-name">Filled from: ${escapeHtml(r.recording_name)}</div>
                                <div class="recording-status status-${r.status}">${r.status}</div>
                            </div>
                            <div class="recording-actions">
                                ${r.status === "done"
                                    ? `<button class="btn btn-secondary" onclick="viewFillResult(${r.id})">View</button>`
                                    : ""}
                            </div>
                        </div>
                    `;
                });
            }

            content.innerHTML = html;
            section.hidden = false;
            section.scrollIntoView({ behavior: "smooth" });
        });
}

/**
 * Hide the fill results section and scroll back to forms.
 */
function hideFillResults() {
    document.getElementById("fill-section").hidden = true;
    document.getElementById("forms-section").scrollIntoView({ behavior: "smooth" });
}


// ============================================================
// Utility Functions
// ============================================================

/**
 * Convert seconds to MM:SS format for timestamp display.
 */
function formatTime(seconds) {
    if (seconds == null) return "00:00";
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

/**
 * Escape HTML special characters to prevent XSS.
 */
function escapeHtml(text) {
    if (!text) return "";
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}


// ============================================================
// Initialize
// ============================================================

// Load recordings and forms on page load
loadRecordings();
loadForms();
