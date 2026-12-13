"use client";

import { useEffect, useRef, useState } from "react";
import {
  AnalysisError, RULE_HELP, analyzeFile, downloadResults, fileProblem, latestAnalysis,
  type IncidentAnalysis, type Share,
} from "@/lib/incident-analysis";

type State =
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "analyzing"; fileName: string }
  | { kind: "ready"; analysis: IncidentAnalysis };

const messageOf = (error: unknown) =>
  error instanceof AnalysisError ? error.message : "Something went wrong. Please try again.";

function Shares({ title, items }: { title: string; items: Share[] }) {
  return (
    <section className="summary-card" aria-label={title}>
      <h3>{title}</h3>
      <ul className="share-list">
        {items.map((item) => (
          <li key={item.value}>
            <div className="share-row">
              <span className="share-label">{item.value}</span>
              <span className="share-value">{item.count} <small>({item.percentage.toFixed(1)}%)</small></span>
            </div>
            <div className="share-track" aria-hidden="true">
              <div className="share-bar" style={{ width: `${item.percentage}%` }} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Results({ analysis }: { analysis: IncidentAnalysis }) {
  const { totals, satisfaction } = analysis;
  const fired = analysis.invalid_by_rule.filter((rule) => rule.count > 0);
  const maxScore = Math.max(1, ...satisfaction.distribution.map((s) => s.count));
  return (
    <>
      <p className="analysis-meta">
        <strong>{analysis.source_file}</strong> · analyzed {new Date(analysis.analyzed_at).toLocaleString()}
      </p>

      <div className="kpi-row" role="list" aria-label="Totals">
        <div className="kpi" role="listitem"><span>Records in file</span><strong>{totals.records}</strong></div>
        <div className="kpi" role="listitem"><span>Valid records</span><strong>{totals.valid}</strong></div>
        <div className={`kpi ${totals.invalid ? "kpi-warning" : ""}`} role="listitem">
          <span>Invalid records</span><strong>{totals.invalid}</strong>
        </div>
        <div className="kpi" role="listitem">
          <span>Satisfaction (closed)</span>
          <strong>{satisfaction.average === null ? "—" : satisfaction.average.toFixed(2)}<small> / 5</small></strong>
        </div>
      </div>

      {totals.invalid > 0 ? (
        <section className="notice warning-notice" role="status" aria-label="Invalid records">
          <p>
            <strong>{totals.invalid} of {totals.records} records are invalid</strong> and were excluded from the
            breakdowns below. They are counted here by rule; patient data is never shown.
          </p>
          <table className="rule-table">
            <thead><tr><th scope="col">Problem</th><th scope="col">What it means</th><th scope="col">Records</th></tr></thead>
            <tbody>
              {fired.map((rule) => (
                <tr key={rule.rule}>
                  <th scope="row">{rule.label}</th>
                  <td>{RULE_HELP[rule.rule] ?? ""}</td>
                  <td className="num">{rule.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">A record that breaks several rules is counted once in each.</p>
        </section>
      ) : (
        <p className="notice success-notice" role="status">All {totals.records} records are valid.</p>
      )}

      <div className="summary-grid">
        <Shares title="By category (valid records)" items={analysis.by_category} />
        <Shares title="By status (valid records)" items={analysis.by_status} />
        <Shares title="By country (valid records)" items={analysis.by_country} />
        <section className="summary-card" aria-label="Satisfaction index">
          <h3>Satisfaction index (closed cases)</h3>
          <p className="hint">Scored cases: {satisfaction.scored_cases} of {satisfaction.closed_cases}</p>
          <ul className="share-list">
            {satisfaction.distribution.map((s) => (
              <li key={s.score}>
                <div className="share-row">
                  <span className="share-label">{s.score} · {s.label}</span>
                  <span className="share-value">{s.count}</span>
                </div>
                <div className="share-track" aria-hidden="true">
                  <div className="share-bar" style={{ width: `${(s.count / maxScore) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </>
  );
}

/** Upload an incidents CSV, see the summary and download it as CSV — no terminal needed. */
export default function IncidentAnalysisPanel() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    latestAnalysis(abort.signal)
      .then((analysis) => setState(analysis ? { kind: "ready", analysis } : { kind: "empty" }))
      .catch((e: unknown) => {
        if (!abort.signal.aborted) { setState({ kind: "empty" }); setError(messageOf(e)); }
      });
    return () => { abort.abort(); controller.current?.abort(); };
  }, []);

  async function analyze(file: File | undefined) {
    if (!file) return;
    const problem = fileProblem(file);
    if (problem) { setError(problem); return; }
    const previous = state;
    controller.current?.abort();
    controller.current = new AbortController();
    setError(null);
    setState({ kind: "analyzing", fileName: file.name });
    try {
      setState({ kind: "ready", analysis: await analyzeFile(file, controller.current.signal) });
    } catch (e) {
      if (controller.current.signal.aborted) return;
      setError(messageOf(e));
      setState(previous.kind === "ready" ? previous : { kind: "empty" });
    } finally {
      if (input.current) input.current.value = "";
    }
  }

  async function download() {
    setDownloading(true);
    setError(null);
    try { await downloadResults(); } catch (e) { setError(messageOf(e)); } finally { setDownloading(false); }
  }

  const busy = state.kind === "analyzing";
  return (
    <>
      <section className="panel" aria-labelledby="upload-title">
        <h2 id="upload-title">Incidents file</h2>
        <div
          className={`dropzone ${dragging ? "dragging" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => { e.preventDefault(); setDragging(false); if (!busy) void analyze(e.dataTransfer.files[0]); }}
        >
          {busy ? (
            <p role="status"><span className="spinner dark" aria-hidden="true" /> Analyzing {state.fileName}…</p>
          ) : (
            <>
              <p><strong>Drag the incidents CSV here</strong> or</p>
              <button type="button" onClick={() => input.current?.click()}>Choose a file</button>
              <p className="hint">
                CSV with the columns incident_id, date, clinic_id, country, category, description, status,
                patient_id and satisfaction_score. The file is analyzed on the server and is not stored: only
                the counts are kept.
              </p>
            </>
          )}
          <input ref={input} type="file" accept=".csv,text/csv" hidden aria-label="Incidents CSV file"
                 onChange={(e) => void analyze(e.target.files?.[0])} />
        </div>
        {error && <div className="notice error-notice" role="alert"><p>{error}</p></div>}
      </section>

      <section className="panel" aria-labelledby="results-title" aria-busy={state.kind === "loading" || busy}>
        <div className="page-header">
          <h2 id="results-title">Results</h2>
          {state.kind === "ready" && (
            <button type="button" onClick={() => void download()} disabled={downloading}>
              {downloading ? "Preparing…" : "Download results (CSV)"}
            </button>
          )}
        </div>
        {state.kind === "loading" && <p role="status"><span className="spinner dark" aria-hidden="true" /> Loading…</p>}
        {(state.kind === "empty" || (busy && !("analysis" in state))) && (
          <p className="hint">Upload a file to see the summary.</p>
        )}
        {state.kind === "ready" && <Results analysis={state.analysis} />}
      </section>
    </>
  );
}
