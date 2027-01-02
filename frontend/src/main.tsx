import { useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type Entry = {
  entry_id: number;
  day: string;
  start_period: number;
  end_period: number;
  session_type: string;
  section_id: number;
  subject_id: number;
  section_label: string;
  subject_name: string;
  subject_code: string;
  subject_acronym: string;
  subject_sub_acronym: string;
  faculty_name: string;
  room_name: string;
};
type Job = { job_id: number; status: string; algorithm?: string; diagnostics?: Record<string, unknown>; violations?: unknown[]; runtime_seconds?: number };
type UploadResult = {
  job_id: number;
  status: "queued";
  dataset_name: string;
};
type View = "master" | "faculty" | "section" | "room";
const API = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, init);
  if (!response.ok) {
    const message = await response.text();
    throw new Error(`${response.status}: ${message || response.statusText}`);
  }
  return response.json() as Promise<T>;
}

function App() {
  const [health, setHealth] = useState("checking");
  const [view, setView] = useState<View>("master");
  const [filterId, setFilterId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [datasetFile, setDatasetFile] = useState<File | null>(null);
  const [datasetMessage, setDatasetMessage] = useState("");
  const [hasUploadedDataset, setHasUploadedDataset] = useState(false);

  const loadHealth = useCallback(async () => {
    try { await request("/health"); setHealth("online"); }
    catch { setHealth("offline"); }
  }, []);

  const loadView = useCallback(async () => {
    setBusy(true); setError("");
    try {
      const version = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
      const path = view === "master"
        ? `/api/timetable/master${version}`
        : filterId ? `/api/timetable/${view}/${encodeURIComponent(filterId)}${version}` : "";
      if (!hasUploadedDataset) throw new Error("Upload a ZIP dataset before loading timetable results.");
      if (!path) throw new Error(`Enter a ${view} id before loading this view.`);
      const result = await request<{ entries: Entry[] }>(path);
      setEntries(result.entries);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to load timetable."); }
    finally { setBusy(false); }
  }, [filterId, hasUploadedDataset, versionId, view]);

  useEffect(() => { void loadHealth(); }, [loadHealth]);

  useEffect(() => {
    if (!job || ["succeeded", "failed", "infeasible"].includes(job.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const nextJob = await request<Job>(`/api/timetable/jobs/${job.job_id}`);
        setJob(nextJob);
        const version = nextJob.diagnostics?.version_id;
        if (version && ["succeeded", "infeasible"].includes(nextJob.status)) {
          const versionId = String(version);
          setVersionId(versionId);
          setView("master");
          const result = await request<{ entries: Entry[] }>(`/api/timetable/master?version_id=${versionId}`);
          setEntries(result.entries);
          if (nextJob.diagnostics?.dataset_name) {
            const datasetName = String(nextJob.diagnostics.dataset_name);
            const issueCount = nextJob.violations?.length ?? 0;
            setDatasetMessage(nextJob.status === "succeeded"
              ? `${datasetName} loaded: ${result.entries.length} entries generated.`
              : `${datasetName} loaded, but generation finished as ${nextJob.status}. ${issueCount} issue(s) reported.`);
          }
        }
      }
      catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to poll generation job."); }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [job]);

  async function generate() {
    if (!hasUploadedDataset) {
      setError("Upload a ZIP dataset before generating a timetable.");
      return;
    }
    setBusy(true); setError("");
    try { setJob(await request<Job>("/api/timetable/generate?algorithm=cp-sat", { method: "POST" })); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to start generation."); }
    finally { setBusy(false); }
  }

  async function uploadDataset() {
    if (!datasetFile) {
      setError("Choose a ZIP file containing the institutional CSV dataset.");
      return;
    }
    setBusy(true); setError(""); setDatasetMessage("");
    const form = new FormData();
    form.append("file", datasetFile);
    try {
      const result = await request<UploadResult>("/api/timetable/datasets/upload", { method: "POST", body: form });
      setHasUploadedDataset(true);
      setJob({ job_id: result.job_id, status: result.status, algorithm: "cp-sat", diagnostics: { dataset_name: result.dataset_name, algorithm: "cp-sat" } });
      setDatasetMessage(`${result.dataset_name} uploaded. Processing and timetable generation started automatically.`);
      setDatasetFile(null);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to upload dataset."); }
    finally { setBusy(false); }
  }

  const exportUrl = useMemo(() => {
    const params = new URLSearchParams();
    if (versionId) params.set("version_id", versionId);
    if (view === "section" && filterId) params.set("section_id", filterId);
    const suffix = params.toString();
    return `${API}/api/timetable/export/excel${suffix ? `?${suffix}` : ""}`;
  }, [filterId, versionId, view]);

  return <main className="shell">
    <header className="hero"><div><p className="eyebrow">COLLEGE OPERATIONS</p><h1>Timetable command center</h1><p className="subtitle">Generate, inspect, and export the latest schedule using the CP-SAT solver.</p></div><div className="hero-status"><span className="algorithm">CP-SAT</span><span className={`status ${health}`}><i /> API {health}</span></div></header>
    <section className="controls panel">
      <div className="tabs">{(["master", "faculty", "section", "room"] as View[]).map(item => <button className={view === item ? "active" : ""} key={item} onClick={() => setView(item)}>{item[0].toUpperCase() + item.slice(1)}</button>)}</div>
      <div className="form-row">{view !== "master" && <label>{view} id<input value={filterId} onChange={event => setFilterId(event.target.value)} inputMode="numeric" placeholder="e.g. 1" disabled={!hasUploadedDataset} /></label>}<label>version id (optional)<input value={versionId} onChange={event => setVersionId(event.target.value)} inputMode="numeric" placeholder="latest" disabled={!hasUploadedDataset} /></label><button className="primary" onClick={() => void loadView()} disabled={busy || !hasUploadedDataset}>↻ {busy ? "Loading" : "Load view"}</button>{hasUploadedDataset ? <a className="download" href={exportUrl}>⇩ Export Excel</a> : <span className="download disabled">⇩ Upload a dataset first</span>}</div>
    </section>
    <section className="upload panel"><div><h2>Upload a dataset</h2><p>Upload a ZIP containing the institutional CSV files. The backend replaces the active dataset and generates a timetable.</p></div><div className="upload-row"><input className="file-input" type="file" accept=".zip,application/zip" onChange={event => setDatasetFile(event.target.files?.[0] ?? null)} disabled={busy || job?.status === "queued" || job?.status === "running"} /><button className="primary" onClick={() => void uploadDataset()} disabled={busy || !datasetFile || job?.status === "queued" || job?.status === "running"}>{busy ? "Uploading…" : job?.status === "queued" || job?.status === "running" ? "Processing…" : "Upload and generate"}</button></div>{datasetMessage && <p className="success">✓ {datasetMessage}</p>}</section>
    <section className="actions panel"><div><h2>Generation</h2><p>{hasUploadedDataset ? "CP-SAT runs asynchronously with hard faculty, room, section, availability, and period constraints." : "Upload a dataset to enable timetable generation. Predefined database results are not displayed."}</p></div><button className="primary" onClick={() => void generate()} disabled={busy || !hasUploadedDataset || job?.status === "running" || job?.status === "queued"}>Generate timetable</button>{job && <div className="job"><strong>Job #{job.job_id}</strong><span className="algorithm">{job.algorithm || "CP-SAT"}</span><span className={`job-status ${job.status}`}>{job.status}</span>{job.runtime_seconds != null && <small>{job.runtime_seconds.toFixed(2)}s</small>}</div>}</section>
    {error && <div className="error" role="alert">{error}</div>}
    <section className="panel table-panel"><div className="table-heading"><div><h2>{view === "master" ? "Master timetable" : `${view[0].toUpperCase() + view.slice(1)} timetable`}</h2><p>{entries.length} scheduled {entries.length === 1 ? "entry" : "entries"}</p></div><button onClick={() => void loadHealth()}>Check API</button></div><div className="table-wrap"><table><thead><tr><th>Day</th><th>Periods</th><th>Section</th><th>Subject</th><th>Faculty</th><th>Room</th><th>Type</th></tr></thead><tbody>{entries.map(entry => <tr key={entry.entry_id}><td>{entry.day}</td><td>P{entry.start_period}{entry.end_period !== entry.start_period ? `–P${entry.end_period}` : ""}</td><td>{entry.section_label}</td><td><strong>{entry.subject_acronym || entry.subject_code}</strong><small>{entry.subject_name}</small></td><td>{entry.faculty_name}</td><td>{entry.room_name}</td><td><span className="tag">{entry.session_type}</span></td></tr>)}{entries.length === 0 && <tr><td className="empty" colSpan={7}>No timetable entries found. Generate a timetable or check the selected filter.</td></tr>}</tbody></table></div></section>
  </main>;
}

createRoot(document.getElementById("root")!).render(<App />);
