import api from "@/lib/axios";
import type { Page } from "@/api/standards";

// ── Types ─────────────────────────────────────────────────────────────────────

export interface Document {
  id: string;
  standard_id: string;
  version_number: number;
  filename: string;
  file_size_bytes: number;
  sha256_checksum: string;
  mime_type: string;
  change_notes: string | null;
  uploaded_by: string;
  uploaded_at: string;
  is_current: boolean;
  tags: DocumentTag | null;
}

export interface DocumentDownloadResponse {
  document_id: string;
  filename: string;
  download_url: string;
  expires_in_seconds: number | null;
}

export interface DocumentTag {
  status: "pending" | "ok" | "failed";
  document_type: string | null;
  summary: string | null;
  department: string | null;
  raw_response: Record<string, unknown> | null;
  error_message: string | null;
  completed_at: string | null;
}

export interface UploadProgressCallback {
  (percentCompleted: number): void;
}

// ── API functions ─────────────────────────────────────────────────────────────

/** List all document versions for a standard (newest first). */
export async function listDocuments(
  standardId: string,
  page = 1,
  pageSize = 50
): Promise<Page<Document>> {
  const { data } = await api.get<Page<Document>>(
    `/api/v1/standards/${standardId}/documents`,
    { params: { page, page_size: pageSize } }
  );
  return data;
}

/**
 * Upload a new document version.
 * Uses multipart/form-data with Axios onUploadProgress for progress tracking.
 *
 * @param standardId  UUID of the standard to attach the document to
 * @param file        The File object from the file picker
 * @param changeNotes Optional description of what changed in this version
 * @param onProgress  Callback fired with percent (0–100) as upload progresses
 * @param confirmMismatch  Send true after the user confirms a file the server flagged as
 *                    possibly belonging to a different standard (error code DOCUMENT_MISMATCH)
 */
export async function uploadDocument(
  standardId: string,
  file: File,
  changeNotes?: string,
  onProgress?: UploadProgressCallback,
  confirmMismatch = false
): Promise<Document> {
  const formData = new FormData();
  formData.append("file", file);
  if (confirmMismatch) {
    formData.append("confirm_mismatch", "true");
  }
  if (changeNotes) {
    formData.append("change_notes", changeNotes);
  }

  const { data } = await api.post<Document>(
    `/api/v1/standards/${standardId}/documents`,
    formData,
    {
      headers: { "Content-Type": "multipart/form-data" },
      onUploadProgress: (progressEvent) => {
        if (onProgress && progressEvent.total) {
          const percent = Math.round(
            (progressEvent.loaded * 100) / progressEvent.total
          );
          onProgress(percent);
        }
      },
    }
  );
  return data;
}

/**
 * Document download.
 *
 * Asks the API for a download link (with the login token), then:
 * - S3 storage: opens the short-lived pre-signed link directly, so the browser
 *   downloads from S3 itself. The file is not read through the page, so it does
 *   not depend on S3 allowing cross-site requests.
 * - Local storage: fetches the file through the API with the token as a Blob.
 */
export async function downloadDocumentBlob(
  documentId: string,
  filename: string
): Promise<void> {
  const { data: link } = await api.get<DocumentDownloadResponse>(
    `/api/v1/documents/${documentId}/download-link`
  );

  if (link.expires_in_seconds != null) {
    const a = document.createElement("a");
    a.href = link.download_url;
    a.download = filename;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    return;
  }

  const { data } = await api.get<Blob>(
    `/api/v1/documents/${documentId}/download`,
    { responseType: "blob" }
  );
  const blobUrl = URL.createObjectURL(data);
  const a = document.createElement("a");
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Free the object URL shortly after to avoid memory leak
  setTimeout(() => URL.revokeObjectURL(blobUrl), 10_000);
}

/** Soft-delete a document version (admin only). */
export async function deleteDocument(documentId: string): Promise<void> {
  await api.delete(`/api/v1/documents/${documentId}`);
}

/** Reset a document's AI tagging to pending and re-dispatch it (manager+). */
export async function retagDocument(documentId: string): Promise<Document> {
  const { data } = await api.post<Document>(`/api/v1/documents/${documentId}/retag`);
  return data;
}

// ── Helpers ────────────────────────────────────────────────────────────────────

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

export function mimeTypeLabel(mimeType: string): string {
  const map: Record<string, string> = {
    "application/pdf": "PDF",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "DOCX",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "XLSX",
    "application/msword": "DOC",
    "application/vnd.ms-excel": "XLS",
  };
  return map[mimeType] ?? mimeType.split("/")[1]?.toUpperCase() ?? "FILE";
}
