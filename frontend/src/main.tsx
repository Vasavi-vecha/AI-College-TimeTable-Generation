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
type Job = { job_id: number; status: string; diagnostics?: Record<string, unknown>; violations?: unknown[]; runtime_seconds?: number };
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
      if (!path) throw new Error(`Enter a ${view} id before loading this view.`);
      const result = await request<{ entries: Entry[] }>(path);
      setEntries(result.entries);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to load timetable."); }
    finally { setBusy(false); }
  }, [filterId, versionId, view]);

  useEffect(() => { void loadHealth(); void loadView(); }, [loadHealth, loadView]);

  useEffect(() => {
    if (!job || ["succeeded", "failed", "infeasible"].includes(job.status)) return;
    const timer = window.setInterval(async () => {
      try { setJob(await request<Job>(`/api/timetable/jobs/${job.job_id}`)); }
      catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to poll generation job."); }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [job]);

  async function generate() {
    setBusy(true); setError("");
    try { setJob(await request<Job>("/api/timetable/generate?algorithm=brute-force", { method: "POST" })); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to start generation."); }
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
    <header className="hero"><div><p className="eyebrow">COLLEGE OPERATIONS</p><h1>Timetable command center</h1><p className="subtitle">Generate, inspect, and export the latest schedule from the FastAPI service.</p></div><span className={`status ${health}`}><i /> API {health}</span></header>
    <section className="controls panel">
      <div className="tabs">{(["master", "faculty", "section", "room"] as View[]).map(item => <button className={view === item ? "active" : ""} key={item} onClick={() => setView(item)}>{item[0].toUpperCase() + item.slice(1)}</button>)}</div>
      <div className="form-row">{view !== "master" && <label>{view} id<input value={filterId} onChange={event => setFilterId(event.target.value)} inputMode="numeric" placeholder="e.g. 1" /></label>}<label>version id (optional)<input value={versionId} onChange={event => setVersionId(event.target.value)} inputMode="numeric" placeholder="latest" /></label><button className="primary" onClick={() => void loadView()} disabled={busy}>↻ {busy ? "Loading" : "Load view"}</button><a className="download" href={exportUrl}>⇩ Export Excel</a></div>
    </section>
    <section className="actions panel"><div><h2>Generation</h2><p>Runs the backend solver asynchronously, then you can reload the view.</p></div><button className="primary" onClick={() => void generate()} disabled={busy || job?.status === "running" || job?.status === "queued"}>Generate timetable</button>{job && <div className="job"><strong>Job #{job.job_id}</strong><span className={`job-status ${job.status}`}>{job.status}</span>{job.runtime_seconds != null && <small>{job.runtime_seconds.toFixed(2)}s</small>}</div>}</section>
    {error && <div className="error" role="alert">{error}</div>}
    <section className="panel table-panel"><div className="table-heading"><div><h2>{view === "master" ? "Master timetable" : `${view[0].toUpperCase() + view.slice(1)} timetable`}</h2><p>{entries.length} scheduled {entries.length === 1 ? "entry" : "entries"}</p></div><button onClick={() => void loadHealth()}>Check API</button></div><div className="table-wrap"><table><thead><tr><th>Day</th><th>Periods</th><th>Section</th><th>Subject</th><th>Faculty</th><th>Room</th><th>Type</th></tr></thead><tbody>{entries.map(entry => <tr key={entry.entry_id}><td>{entry.day}</td><td>P{entry.start_period}{entry.end_period !== entry.start_period ? `–P${entry.end_period}` : ""}</td><td>{entry.section_label}</td><td><strong>{entry.subject_acronym || entry.subject_code}</strong><small>{entry.subject_name}</small></td><td>{entry.faculty_name}</td><td>{entry.room_name}</td><td><span className="tag">{entry.session_type}</span></td></tr>)}{entries.length === 0 && <tr><td className="empty" colSpan={7}>No timetable entries found. Generate a timetable or check the selected filter.</td></tr>}</tbody></table></div></section>
  </main>;
}

createRoot(document.getElementById("root")!).render(<App />);
