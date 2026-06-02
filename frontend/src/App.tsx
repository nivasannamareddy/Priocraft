import React, { useEffect, useMemo, useState } from "react";
import { Activity, LogIn, LogOut, RefreshCw, Send, ShieldAlert } from "lucide-react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type JobType = "ETL" | "REPORT" | "NOTIFICATION" | "SYNC" | "CLEANUP";
type JobStatus = "PENDING" | "CLAIMED" | "RUNNING" | "COMPLETED" | "FAILED" | "DEAD";

type Job = {
  job_id: string;
  job_type: JobType;
  status: JobStatus;
  priority_hint: number;
  estimated_duration: number;
  ml_score: number;
  ml_score_confidence: number;
  ml_model_version: string;
  submitted_at: string;
};

type Metrics = {
  queue_depth_by_job_type: Record<JobType, number>;
  worker_count: number;
  throughput_per_minute: number;
  average_latency_seconds: number;
  failure_rate: number;
};

const API = import.meta.env.VITE_API_BASE ?? "http://localhost:8000";
const AUTH_ISSUER = import.meta.env.VITE_AUTH_ISSUER?.replace(/\/$/, "") ?? "";
const AUTH_CLIENT_ID = import.meta.env.VITE_AUTH_CLIENT_ID ?? "";
const AUTH_AUDIENCE = import.meta.env.VITE_AUTH_AUDIENCE ?? "";
const AUTH_SCOPE = import.meta.env.VITE_AUTH_SCOPE ?? "openid profile email";
const AUTH_AUTHORIZE_ENDPOINT = import.meta.env.VITE_AUTH_AUTHORIZE_ENDPOINT ?? `${AUTH_ISSUER}/authorize`;
const AUTH_TOKEN_ENDPOINT = import.meta.env.VITE_AUTH_TOKEN_ENDPOINT ?? `${AUTH_ISSUER}/oauth/token`;
const AUTH_REDIRECT_URI = `${window.location.origin}${window.location.pathname}`;
const OIDC_ENABLED = Boolean(AUTH_ISSUER && AUTH_CLIENT_ID);

function authHeaders(): HeadersInit {
  const token = sessionStorage.getItem("queue_access_token") ?? "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function base64Url(bytes: ArrayBuffer) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function randomString() {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  return base64Url(bytes.buffer);
}

async function sha256(value: string) {
  return crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
}

function App() {
  const [token, setToken] = useState(sessionStorage.getItem("queue_access_token") ?? "");
  const [jobs, setJobs] = useState<Job[]>([]);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [jobType, setJobType] = useState<JobType>("ETL");
  const [priorityHint, setPriorityHint] = useState(3);
  const [estimatedDuration, setEstimatedDuration] = useState(1);
  const [error, setError] = useState("");

  const depthTotal = useMemo(
    () => Object.values(metrics?.queue_depth_by_job_type ?? {}).reduce((sum, value) => sum + value, 0),
    [metrics],
  );

  async function login() {
    if (!OIDC_ENABLED) {
      setError("OIDC is not configured. Set VITE_AUTH_ISSUER and VITE_AUTH_CLIENT_ID.");
      return;
    }
    const verifier = randomString();
    const state = randomString();
    const challenge = base64Url(await sha256(verifier));
    sessionStorage.setItem("queue_pkce_verifier", verifier);
    sessionStorage.setItem("queue_oauth_state", state);

    const params = new URLSearchParams({
      client_id: AUTH_CLIENT_ID,
      redirect_uri: AUTH_REDIRECT_URI,
      response_type: "code",
      scope: AUTH_SCOPE,
      state,
      code_challenge: challenge,
      code_challenge_method: "S256",
    });
    if (AUTH_AUDIENCE) params.set("audience", AUTH_AUDIENCE);
    window.location.assign(`${AUTH_AUTHORIZE_ENDPOINT}?${params.toString()}`);
  }

  async function exchangeCode(code: string, state: string) {
    const expectedState = sessionStorage.getItem("queue_oauth_state");
    const verifier = sessionStorage.getItem("queue_pkce_verifier");
    if (!expectedState || !verifier || expectedState !== state) {
      throw new Error("Login state did not match");
    }
    const response = await fetch(AUTH_TOKEN_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        grant_type: "authorization_code",
        client_id: AUTH_CLIENT_ID,
        code,
        redirect_uri: AUTH_REDIRECT_URI,
        code_verifier: verifier,
      }),
    });
    if (!response.ok) throw new Error(`Token exchange failed: ${response.status}`);
    const payload = await response.json();
    if (typeof payload.access_token !== "string") throw new Error("Token response did not include access_token");
    sessionStorage.setItem("queue_access_token", payload.access_token);
    setToken(payload.access_token);
    sessionStorage.removeItem("queue_pkce_verifier");
    sessionStorage.removeItem("queue_oauth_state");
    window.history.replaceState({}, document.title, AUTH_REDIRECT_URI);
  }

  function logout() {
    sessionStorage.removeItem("queue_access_token");
    setToken("");
    setJobs([]);
    setMetrics(null);
  }

  async function refresh() {
    setError("");
    try {
      const [jobsResponse, metricsResponse] = await Promise.all([
        fetch(`${API}/api/v1/jobs?page=1&page_size=25`, { headers: authHeaders() }),
        fetch(`${API}/api/v1/metrics`, { headers: authHeaders() }),
      ]);
      if (!jobsResponse.ok) throw new Error(`Jobs request failed: ${jobsResponse.status}`);
      if (!metricsResponse.ok) throw new Error(`Metrics request failed: ${metricsResponse.status}`);
      setJobs((await jobsResponse.json()).items);
      setMetrics(await metricsResponse.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unknown error");
    }
  }

  async function submitJob(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    const response = await fetch(`${API}/api/v1/jobs`, {
      method: "POST",
      headers: {
        ...authHeaders(),
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({
        job_type: jobType,
        payload: { source: "dashboard", submittedAt: new Date().toISOString() },
        priority_hint: priorityHint,
        estimated_duration: estimatedDuration,
      }),
    });
    if (!response.ok) {
      setError(`Submit failed with ${response.status}`);
      return;
    }
    await refresh();
  }

  useEffect(() => {
    sessionStorage.setItem("queue_access_token", token);
    if (token) refresh();
  }, [token]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    const state = params.get("state");
    if (code && state && OIDC_ENABLED) {
      exchangeCode(code, state).catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "Login failed");
      });
    } else if (token) {
      refresh();
    }
    const timer = window.setInterval(() => {
      if (sessionStorage.getItem("queue_access_token")) refresh();
    }, 5000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <main>
      <header className="topbar">
        <div>
          <h1>Priocraft</h1>
          <p>Live priority queues, workers, and scored jobs.</p>
        </div>
        <button onClick={refresh} title="Refresh">
          <RefreshCw size={18} /> Refresh
        </button>
      </header>

      <section className="auth">
        {OIDC_ENABLED ? (
          <div className="auth-row">
            <span>{token ? "Authenticated" : "Sign in to manage jobs"}</span>
            {token ? (
              <button type="button" onClick={logout}>
                <LogOut size={18} /> Sign out
              </button>
            ) : (
              <button type="button" onClick={login}>
                <LogIn size={18} /> Sign in
              </button>
            )}
          </div>
        ) : (
          <label>
            Dev JWT token
            <input value={token} onChange={(event) => setToken(event.target.value)} placeholder="Paste a local dev JWT" />
          </label>
        )}
      </section>

      {error && (
        <div className="error">
          <ShieldAlert size={18} /> {error}
        </div>
      )}

      <section className="stats">
        <article>
          <Activity size={20} />
          <span>Queued</span>
          <strong>{depthTotal}</strong>
        </article>
        <article>
          <span>Workers</span>
          <strong>{metrics?.worker_count ?? 0}</strong>
        </article>
        <article>
          <span>Avg latency</span>
          <strong>{(metrics?.average_latency_seconds ?? 0).toFixed(2)}s</strong>
        </article>
        <article>
          <span>Failure rate</span>
          <strong>{((metrics?.failure_rate ?? 0) * 100).toFixed(1)}%</strong>
        </article>
      </section>

      <section className="layout">
        <form onSubmit={submitJob} className="panel">
          <h2>Submit Job</h2>
          <label>
            Job type
            <select value={jobType} onChange={(event) => setJobType(event.target.value as JobType)}>
              {["ETL", "REPORT", "NOTIFICATION", "SYNC", "CLEANUP"].map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label>
            Priority hint
            <input
              type="number"
              min="1"
              max="5"
              value={priorityHint}
              onChange={(event) => setPriorityHint(Number(event.target.value))}
            />
          </label>
          <label>
            Estimated duration minutes
            <input
              type="number"
              min="0.1"
              step="0.1"
              value={estimatedDuration}
              onChange={(event) => setEstimatedDuration(Number(event.target.value))}
            />
          </label>
          <button type="submit">
            <Send size={18} /> Submit
          </button>
        </form>

        <section className="panel table-panel">
          <h2>Recent Jobs</h2>
          <table>
            <thead>
              <tr>
                <th>Type</th>
                <th>Status</th>
                <th>Priority</th>
                <th>ML score</th>
                <th>Model</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((job) => (
                <tr key={job.job_id}>
                  <td>{job.job_type}</td>
                  <td><span className={`pill ${job.status.toLowerCase()}`}>{job.status}</span></td>
                  <td>{job.priority_hint}</td>
                  <td>{job.ml_score.toFixed(3)}</td>
                  <td>{job.ml_model_version}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
