/**
 * Typed API client for the PaperTrail backend.
 */
import { createClient } from "@/lib/supabase/client";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export interface ResponseMeta {
  page?: number;
  per_page?: number;
  total?: number;
  strategy?: string;
  query?: string;
  matching_filters?: number;
  models?: { sparse?: string; embedding?: string; reranker?: string };
  index_status?: { state: "ready" | "empty" | "unavailable"; indexed_papers?: number };
  degraded?: boolean;
  cold_start?: boolean;
  message?: string | null;
  run_id?: string;
}

export interface ApiError {
  code: string;
  message: string;
  request_id: string;
}

export interface ApiResponse<T> {
  data: T | null;
  meta: ResponseMeta | null;
  error: ApiError | null;
}

export interface Paper {
  id: string;
  doi?: string | null;
  title: string;
  abstract?: string | null;
  year?: number | null;
  venue?: string | null;
  open_access: boolean;
  oa_url?: string | null;
  authors: { name: string; position: number }[];
  topics?: string[];
  source_providers?: string[];
  score?: number;
  explanation?: {
    matched_terms?: string[];
    details?: string[];
  };
}

export interface PaperReference {
  id: string;
  citing_paper_id: string;
  cited_paper_id: string | null;
  doi_fallback: string | null;
  cited_title: string | null;
  cited_year: number | null;
}

export type ReadingStatus = "to_read" | "reading" | "read" | "archived";

export interface Tag {
  id: string;
  name: string;
}

export interface SavedPaper {
  id: string;
  paper_id: string;
  saved_at: string;
  paper_title: string | null;
  paper_year: number | null;
  status: ReadingStatus | null;
  tags: Tag[];
}

export interface Collection {
  id: string;
  name: string;
  description: string | null;
  paper_count: number;
  created_at: string;
  updated_at: string;
}

export interface CollectionPaper {
  paper_id: string;
  title: string;
  year: number | null;
}

export interface Note {
  id: string;
  paper_id: string;
  content: string;
  created_at: string;
  updated_at: string;
  paper_title?: string | null;
}

export interface PaperState {
  saved: boolean;
  status: ReadingStatus | null;
  tags: Tag[];
  collection_ids: string[];
  notes: Note[];
}

export interface WorkspaceSummary {
  saved_papers: number;
  collections: number;
  notes: number;
  reading_queue: number;
}

export interface EvidenceCitation {
  evidence_id: string;
  quote: string | null;
  paper_id: string | null;
  paper_title: string | null;
  chunk_id: string | null;
  source: "full_text" | "abstract" | null;
  page_number: number | null;
  section: string | null;
  passage: string | null;
  structural: Record<string, boolean>;
  semantic: {
    supports: boolean;
    contradicts: boolean;
    entailment_score: number;
    validation_method: string;
  } | null;
  passed: boolean;
  note: string;
}

export interface RAGResult {
  trace_id: string;
  answer: string;
  claims: { text: string; grounded: boolean; citations: EvidenceCitation[] }[];
  grounding_status: "grounded" | "insufficient" | "insufficient_evidence";
  grounded_claim_fraction: number;
  message: string | null;
  evidence: {
    retrieved: number;
    full_text_passages: number;
    abstracts: number;
    excluded_as_suspicious: number;
  };
  semantic_validation: "available" | "unavailable" | "not_run";
}

export interface Review {
  id: string;
  title: string;
  description: string | null;
  status: string;
  paper_count: number;
  created_at: string;
}

export interface ReviewPaper {
  id: string;
  title: string;
  year: number | null;
  venue: string | null;
}

export interface StoredCitation {
  chunk_id: string | null;
  paper_id: string | null;
  paper_title: string | null;
  quote: string | null;
  page_number: number | null;
  section_ref: string | null;
  evidence_source: "full_text" | "abstract" | null;
  evidence_text: string | null;
  structural_valid: boolean | null;
  semantic_valid: boolean | null;
  semantic_score: number | null;
  validation_note: string | null;
}

export interface ReviewSection {
  id: string;
  section_type: string;
  content: string | null;
  is_abstract_only: boolean;
  grounding_status: string | null;
  grounded_claim_fraction: number | null;
  claims: { text: string; grounded: boolean; citations: StoredCitation[] }[];
}

export interface MatrixCell {
  value: string;
  source: { kind: string; section: string | null; page_number: number | null } | null;
}

export const MATRIX_FIELDS = [
  "research_problem",
  "methodology",
  "dataset",
  "key_findings",
  "limitations",
] as const;

export type MatrixRow = {
  paper_id: string;
  title: string;
  year: number | null;
  has_full_text: boolean;
} & Record<(typeof MATRIX_FIELDS)[number], MatrixCell>;

export interface Recommendation {
  paper_id: string;
  title: string;
  year: number | null;
  venue: string | null;
  open_access: boolean;
  score: number;
  explanation: {
    primary_reason: string;
    details: string[];
    component_scores: Record<string, number>;
  };
}

export interface GraphNode {
  id: string;
  type: "paper" | "topic";
  title: string;
  year?: number | null;
  open_access?: boolean;
  is_seed: boolean;
}

export interface GraphEdge {
  source: string;
  target: string;
  type: "cites" | "has_topic";
}

export interface GraphData {
  seed: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  isolated: boolean;
  counts: { cites: number; cited_by: number; references_outside_library: number };
}

export interface Experiment {
  id: string;
  name: string;
  strategy: string;
  status: "pending" | "running" | "complete" | "failed";
  embedding_model: string;
  reranker_model: string | null;
  index_version: string | null;
  created_at: string;
}

export interface MetricResult {
  metric: string;
  value: number | string;
  k: number | null;
}

export interface RagSummary {
  automated: Record<string, string | number | null>;
  human: Record<string, string | number | null>;
}

function failure(code: string, message: string): ApiResponse<never> {
  return { data: null, meta: null, error: { code, message, request_id: "" } };
}

/**
 * Every call returns an envelope. Routes that answer with a bare object, or with
 * nothing, are wrapped so that callers handle one shape.
 */
async function request<T>(endpoint: string, options: RequestInit = {}): Promise<ApiResponse<T>> {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  try {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      cache: "no-store",
      ...options,
      headers,
    });
    if (res.status === 204) {
      return { data: null, meta: null, error: null };
    }
    const body: unknown = await res.json();
    const record = (body ?? {}) as Partial<ApiResponse<T>>;
    if (!res.ok) {
      return record.error
        ? { data: null, meta: record.meta ?? null, error: record.error }
        : failure(`HTTP_${res.status}`, `The request failed with status ${res.status}`);
    }
    if (record && typeof record === "object" && "data" in record) {
      return { data: record.data ?? null, meta: record.meta ?? null, error: record.error ?? null };
    }
    return { data: body as T, meta: null, error: null };
  } catch (err) {
    return failure(
      "NETWORK_ERROR",
      (err instanceof Error && err.message) || "Failed to connect to the backend"
    );
  }
}

export async function accessToken(): Promise<string | null> {
  try {
    const { data } = await createClient().auth.getSession();
    return data.session?.access_token ?? null;
  } catch {
    return null;
  }
}

async function authed<T>(
  endpoint: string,
  method: string = "GET",
  body?: unknown
): Promise<ApiResponse<T>> {
  const token = await accessToken();
  if (!token) return failure("NOT_SIGNED_IN", "Sign in to continue.");
  return request<T>(endpoint, {
    method,
    headers: { Authorization: `Bearer ${token}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const v1 = "/api/v1";
const id = encodeURIComponent;

export async function searchPapers(
  query: string,
  page: number = 1,
  strategy: string = "hybrid_rrf",
  filters: {
    year_from?: number;
    year_to?: number;
    open_access?: boolean;
    source_providers?: string[];
  } = {}
): Promise<ApiResponse<Paper[]>> {
  return request<Paper[]>(`${v1}/search`, {
    method: "POST",
    body: JSON.stringify({ q: query, page, per_page: 20, strategy, ...filters }),
  });
}

export const getPaper = (paperId: string) => request<Paper>(`${v1}/papers/${id(paperId)}`);

export const getPaperReferences = (paperId: string) =>
  request<PaperReference[]>(`${v1}/papers/${id(paperId)}/references`);

export const workspace = {
  summary: () => authed<WorkspaceSummary>(`${v1}/workspace/summary`),
  paperState: (paperId: string) => authed<PaperState>(`${v1}/workspace/papers/${id(paperId)}`),
  saved: () => authed<SavedPaper[]>(`${v1}/workspace/saved-papers?per_page=100`),
  save: (paperId: string) =>
    authed(`${v1}/workspace/saved-papers`, "POST", { paper_id: paperId }),
  unsave: (paperId: string) => authed(`${v1}/workspace/saved-papers/${id(paperId)}`, "DELETE"),
  setStatus: (paperId: string, status: ReadingStatus) =>
    authed(`${v1}/workspace/reading-progress/${id(paperId)}`, "PUT", { status }),
  notes: () => authed<Note[]>(`${v1}/workspace/notes?per_page=100`),
  addNote: (paperId: string, content: string) =>
    authed<Note>(`${v1}/workspace/notes`, "POST", { paper_id: paperId, content }),
  updateNote: (noteId: string, content: string) =>
    authed<Note>(`${v1}/workspace/notes/${id(noteId)}`, "PUT", { content }),
  deleteNote: (noteId: string) => authed(`${v1}/workspace/notes/${id(noteId)}`, "DELETE"),
  tags: () => authed<Tag[]>(`${v1}/workspace/tags`),
  createTag: (name: string) => authed<Tag>(`${v1}/workspace/tags`, "POST", { name }),
  deleteTag: (tagId: string) => authed(`${v1}/workspace/tags/${id(tagId)}`, "DELETE"),
  tagPaper: (paperId: string, tagId: string) =>
    authed(`${v1}/workspace/papers/${id(paperId)}/tags/${id(tagId)}`, "PUT"),
  untagPaper: (paperId: string, tagId: string) =>
    authed(`${v1}/workspace/papers/${id(paperId)}/tags/${id(tagId)}`, "DELETE"),
  collections: () => authed<Collection[]>(`${v1}/collections?per_page=100`),
  createCollection: (name: string) => authed<Collection>(`${v1}/collections`, "POST", { name }),
  renameCollection: (collectionId: string, name: string) =>
    authed<Collection>(`${v1}/collections/${id(collectionId)}`, "PUT", { name }),
  deleteCollection: (collectionId: string) =>
    authed(`${v1}/collections/${id(collectionId)}`, "DELETE"),
  collectionPapers: (collectionId: string) =>
    authed<CollectionPaper[]>(`${v1}/collections/${id(collectionId)}/papers`),
  addToCollection: (collectionId: string, paperId: string) =>
    authed(`${v1}/collections/${id(collectionId)}/papers`, "POST", { paper_id: paperId }),
  removeFromCollection: (collectionId: string, paperId: string) =>
    authed(`${v1}/collections/${id(collectionId)}/papers/${id(paperId)}`, "DELETE"),
};

export const askQuestion = (question: string, paperIds: string[] = []) =>
  authed<RAGResult>(`${v1}/rag/query`, "POST", {
    question,
    paper_ids: paperIds.length > 0 ? paperIds : null,
  });

export const recommendations = {
  personalized: () => authed<Recommendation[]>(`${v1}/recommendations/personalized`),
  event: (paperId: string, eventType: "view" | "click" | "save" | "dismiss") =>
    authed(`${v1}/recommendations/events`, "POST", {
      paper_id: paperId,
      event_type: eventType,
      source: "web",
    }),
};

export const reviews = {
  list: () => authed<Review[]>(`${v1}/reviews?per_page=100`),
  create: (title: string, description: string) =>
    authed<Review>(`${v1}/reviews`, "POST", { title, description }),
  get: (reviewId: string) => authed<Review>(`${v1}/reviews/${id(reviewId)}`),
  papers: (reviewId: string) => authed<ReviewPaper[]>(`${v1}/reviews/${id(reviewId)}/papers`),
  addPaper: (reviewId: string, paperId: string) =>
    authed(`${v1}/reviews/${id(reviewId)}/papers`, "POST", { paper_id: paperId }),
  removePaper: (reviewId: string, paperId: string) =>
    authed(`${v1}/reviews/${id(reviewId)}/papers/${id(paperId)}`, "DELETE"),
  sections: (reviewId: string) =>
    authed<ReviewSection[]>(`${v1}/reviews/${id(reviewId)}/sections`),
  generate: (reviewId: string, section: string) =>
    authed(`${v1}/reviews/${id(reviewId)}/sections/${id(section)}/generate`, "POST"),
  matrix: (reviewId: string) => authed<MatrixRow[]>(`${v1}/reviews/${id(reviewId)}/matrix`),
  /** The export needs the signed-in user, so it is fetched rather than linked. */
  exportMarkdown: async (reviewId: string): Promise<ApiResponse<string>> => {
    const token = await accessToken();
    if (!token) return failure("NOT_SIGNED_IN", "Sign in to continue.");
    try {
      const res = await fetch(`${API_BASE_URL}${v1}/reviews/${id(reviewId)}/export`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) return failure(`HTTP_${res.status}`, "The export failed.");
      return { data: await res.text(), meta: null, error: null };
    } catch {
      return failure("NETWORK_ERROR", "Failed to connect to the backend");
    }
  },
};

export const graph = {
  seed: (paperId: string, query: string) =>
    request<GraphData>(`${v1}/graph/seed/${id(paperId)}?${query}`),
  expand: (paperId: string, existing: string[], query: string) => {
    const params = new URLSearchParams(query);
    params.set("existing_ids", existing.join(","));
    return request<GraphData>(`${v1}/graph/expand/${id(paperId)}?${params.toString()}`);
  },
  topics: () => request<{ topic: string; count: number }[]>(`${v1}/graph/topics`),
};

export const evaluation = {
  experiments: () => authed<Experiment[]>(`${v1}/evaluation/experiments`),
  results: (experimentId: string) =>
    authed<MetricResult[]>(`${v1}/evaluation/experiments/${id(experimentId)}/results`),
  ragSummary: () => authed<RagSummary>(`${v1}/evaluation/rag/summary`),
};
