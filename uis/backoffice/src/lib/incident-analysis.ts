/**
 * Incident file analyzer — client of POST /api/incidents/analyze and GET /api/incidents/results/export
 * (through the backoffice proxy, which adds the session token).
 *
 * The CSV goes straight to the API; the browser only ever receives counts (no patient data).
 */

export interface Share { value: string; count: number; percentage: number }
export interface RuleCount { rule: string; label: string; count: number }
export interface ScoreCount { score: number; label: string; count: number }

export interface IncidentAnalysis {
  source_file: string;
  analyzed_at: string;
  totals: { records: number; valid: number; invalid: number };
  invalid_by_rule: RuleCount[];
  by_category: Share[];
  by_status: Share[];
  by_country: Share[];
  satisfaction: { closed_cases: number; scored_cases: number; average: number | null; distribution: ScoreCount[] };
}

export class AnalysisError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
  }
}

export const MAX_UPLOAD_MB = 200;
const TIMEOUT_MS = 120_000; // a production export can be large

/** Plain-language explanation of each validation rule (BRIEFING «Reglas de registros inválidos»). */
export const RULE_HELP: Record<string, string> = {
  invalid_clinic_id: "The clinic code is empty or is not one of the 12 HealthCore clinics.",
  country_mismatch: "The country does not match the country of the clinic.",
  invalid_category: "The category is empty or is not one of the 5 valid categories.",
  empty_description: "The description is empty or shorter than 5 characters.",
  missing_patient_id: "The patient identifier is missing or not in the PAT-XXXXXX format.",
  closed_without_score: "The case is CLOSED but has no satisfaction score.",
  score_out_of_range: "The satisfaction score is not a whole number from 1 to 5.",
  invalid_status: "The status is empty or not OPEN, CLOSED or DISCARDED.",
  invalid_date: "The date is missing or not in the YYYY-MM-DD format.",
  invalid_incident_id: "The incident id is missing or not in the HC-XXXXXX format.",
  malformed_row: "The row has more or fewer columns than the header.",
};

async function detailOf(response: Response): Promise<string | null> {
  try {
    const body: unknown = await response.json();
    if (typeof body === "object" && body !== null && typeof (body as { detail?: unknown }).detail === "string") {
      const detail = (body as { detail: string }).detail;
      return detail.length <= 300 ? detail : null;
    }
  } catch {
    // not JSON
  }
  return null;
}

function messageFor(status: number, detail: string | null): string {
  if (status === 401) return "Your session has expired. Please sign in again.";
  if (status === 413) return detail ?? `The file is larger than ${MAX_UPLOAD_MB} MB.`;
  if (status === 400 || status === 415) return detail ?? "The file could not be read as an incidents CSV.";
  if (status === 404) return detail ?? "There is no analysis yet.";
  return "The analysis service is temporarily unavailable. Please try again in a moment.";
}

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const timeout = AbortSignal.timeout(TIMEOUT_MS);
  const signal = init.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
  let response: Response;
  try {
    response = await fetch(`/api/incidents${path}`, { ...init, signal, cache: "no-store" });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new AnalysisError(timeout.aborted ? "The analysis is taking too long. Please try again."
      : "We couldn't reach the analysis service. Check your connection and try again.", 0);
  }
  if (!response.ok) throw new AnalysisError(messageFor(response.status, await detailOf(response)), response.status);
  return response;
}

function isAnalysis(value: unknown): value is IncidentAnalysis {
  const v = value as IncidentAnalysis;
  return typeof value === "object" && value !== null && typeof v.totals?.records === "number"
    && Array.isArray(v.invalid_by_rule) && Array.isArray(v.by_category) && Array.isArray(v.by_status)
    && Array.isArray(v.by_country) && Array.isArray(v.satisfaction?.distribution);
}

async function analysisFrom(response: Response): Promise<IncidentAnalysis> {
  const body: unknown = await response.json().catch(() => null);
  if (!isAnalysis(body)) throw new AnalysisError("We received an unexpected response. Please try again.", response.status);
  return body;
}

/** Client-side checks before uploading (the API checks the same and more). */
export function fileProblem(file: File): string | null {
  if (!file.name.toLowerCase().endsWith(".csv")) return "Choose a .csv file.";
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return `The file is larger than ${MAX_UPLOAD_MB} MB.`;
  return null;
}

export async function analyzeFile(file: File, signal?: AbortSignal): Promise<IncidentAnalysis> {
  const form = new FormData();
  form.append("file", file, file.name);
  return analysisFrom(await call("/analyze", { method: "POST", body: form, signal }));
}

/** The latest analysis of the department, or null when there is none yet. */
export async function latestAnalysis(signal?: AbortSignal): Promise<IncidentAnalysis | null> {
  try {
    return await analysisFrom(await call("/results/latest", { signal }));
  } catch (error) {
    if (error instanceof AnalysisError && error.status === 404) return null;
    throw error;
  }
}

/** Download the latest analysis as CSV (metric, value, percentage). */
export async function downloadResults(): Promise<void> {
  const response = await call("/results/export");
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "incident-analysis.csv";
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
