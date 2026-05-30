export interface FileSummary {
  id: number;
  project_id: number;
  filename: string;
  file_type: string;
  page_count: number | null;
  status: string;
  error_message: string | null;
  created_at: string;
}

export interface ProjectSummary {
  id: number;
  name: string;
  status: string;
  file_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectDetail extends ProjectSummary {
  files: FileSummary[];
}

export interface ObjectSummary {
  id: number;
  project_id: number;
  file_id: number;
  object_type: string;
  display_text: string;
  page_start: number | null;
  page_end: number | null;
  heading_path: string[];
  parent_id: number | null;
  target_object_id: number | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface LinkedObjectSummary {
  id: number;
  object_type: string;
  display_text: string;
}

export interface ObjectDetail {
  id: number;
  object_type: string;
  display_text: string;
  embedding_text: string;
  page_start: number | null;
  page_end: number | null;
  heading_path: string[];
  parent_id: number | null;
  target_object_id: number | null;
  metadata: Record<string, unknown>;
  linked_parent: LinkedObjectSummary | null;
  linked_target: LinkedObjectSummary | null;
}

export interface SourceReference {
  object_id: number | null;
  display_text: string;
  file_name: string | null;
  page: number | null;
  heading_path: string[];
  object_type: string | null;
  caption: string | null;
}

export interface ChatResponse {
  session_id: number;
  answer: string;
  sources: SourceReference[];
  retrieval_trace?: Record<string, unknown> | null;
}

export interface RetrievalContextReference {
  object_id: number;
  object_type: string;
  display_text: string;
  page_start: number | null;
  page_end: number | null;
  heading_path: string[];
  file_name: string | null;
  caption: string | null;
  score: number;
}

export interface DebugRetrieveResponse {
  sources: SourceReference[];
  contexts: RetrievalContextReference[];
  retrieval_trace: {
    raw_hits?: Array<Record<string, unknown>>;
    grouped_results?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  };
}

export interface ListObjectsFilters {
  object_type?: string;
  file_id?: number;
  page?: number;
  heading?: string;
}

const API_BASE = "/api";

function formatDetail(detail: unknown): string | null {
  if (typeof detail === "string") {
    return detail;
  }

  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => formatDetail(item))
      .filter((item): item is string => Boolean(item));
    return parts.length > 0 ? parts.join("; ") : null;
  }

  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    const location = Array.isArray(record.loc) ? record.loc.join(".") : null;
    const message =
      typeof record.msg === "string"
        ? record.msg
        : typeof record.detail === "string"
          ? record.detail
          : null;

    if (location && message) {
      return `${location}: ${message}`;
    }
    if (message) {
      return message;
    }

    const compact = Object.entries(record)
      .map(([key, value]) => {
        const formattedValue = formatDetail(value);
        if (!formattedValue) {
          return null;
        }
        return `${key}: ${formattedValue}`;
      })
      .filter((item): item is string => Boolean(item));

    return compact.length > 0 ? compact.join(", ") : JSON.stringify(detail);
  }

  if (detail == null) {
    return null;
  }

  return String(detail);
}

function parseErrorMessage(rawBody: string, contentType: string | null, status: number) {
  try {
    const parsed = JSON.parse(rawBody) as { detail?: unknown };
    const formattedDetail = formatDetail(parsed.detail);
    if (formattedDetail) {
      return formattedDetail;
    }
  } catch {
    if (contentType?.includes("application/json")) {
      // Fall back to the raw response body if JSON parsing fails.
    }
  }

  return rawBody || `Request failed with status ${status}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);

  if (!response.ok) {
    const rawBody = await response.text();
    const message = parseErrorMessage(
      rawBody,
      response.headers.get("content-type"),
      response.status,
    );
    throw new Error(message);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function buildQuery(params: Record<string, string>) {
  const searchParams = new URLSearchParams(params);
  const query = searchParams.toString();
  return query ? `?${query}` : "";
}

export async function uploadProject(files: File[]): Promise<ProjectDetail> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  return request<ProjectDetail>("/projects/upload", {
    method: "POST",
    body: formData,
  });
}

export async function listProjects(): Promise<ProjectSummary[]> {
  return request<ProjectSummary[]>("/projects");
}

export async function getProject(projectId: string): Promise<ProjectDetail> {
  return request<ProjectDetail>(`/projects/${projectId}`);
}

export async function renameProject(
  projectId: string,
  name: string,
): Promise<ProjectDetail> {
  return request<ProjectDetail>(`/projects/${projectId}`, {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ name }),
  });
}

export async function deleteProject(projectId: string | number): Promise<void> {
  await request<void>(`/projects/${projectId}`, {
    method: "DELETE",
  });
}

export async function listObjects(
  projectId: string,
  filters: ListObjectsFilters,
): Promise<ObjectSummary[]> {
  const params: Record<string, string> = {};

  if (filters.object_type) {
    params.object_type = filters.object_type;
  }
  if (typeof filters.file_id === "number") {
    params.file_id = String(filters.file_id);
  }
  if (typeof filters.page === "number") {
    params.page = String(filters.page);
  }
  if (filters.heading) {
    params.heading = filters.heading;
  }

  return request<ObjectSummary[]>(
    `/projects/${projectId}/objects${buildQuery(params)}`,
  );
}

export async function getObject(objectId: number | string): Promise<ObjectDetail> {
  return request<ObjectDetail>(`/objects/${objectId}`);
}

export async function debugRetrieve(
  projectId: string,
  message: string,
): Promise<DebugRetrieveResponse> {
  return request<DebugRetrieveResponse>(`/projects/${projectId}/debug/retrieve`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ question: message }),
  });
}

export async function sendChatMessage(
  projectId: string,
  message: string,
  sessionId?: string,
): Promise<ChatResponse> {
  return request<ChatResponse>(`/projects/${projectId}/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      question: message,
      session_id: sessionId ? Number(sessionId) : undefined,
    }),
  });
}
