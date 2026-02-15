import { useEffect, useMemo, useState } from 'react';

const COMMON_SITE_OPTIONS = [
  'amazon.in',
  'books.toscrape.com',
  'quotes.toscrape.com',
  'demo.opencart.com',
  'www.scrapethissite.com',
];

function toPercent(n, total) {
  if (!total) return '0%';
  return `${Math.round((n / total) * 100)}%`;
}

function compactFlow(flow) {
  if (flow.flow_string) return flow.flow_string;
  if (!Array.isArray(flow.type_sequence)) return '';
  return flow.type_sequence.join(' -> ');
}

export default function App() {
  const [sites, setSites] = useState([]);
  const [selectedIdx, setSelectedIdx] = useState(0);

  const [apiBase, setApiBase] = useState('http://127.0.0.1:8787');
  const [dbPath, setDbPath] = useState('outputs/amazon.db');
  const [siteFilter, setSiteFilter] = useState('amazon.in');
  const [latestSession, setLatestSession] = useState(null);
  const [recentSessions, setRecentSessions] = useState([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [trackerError, setTrackerError] = useState('');
  const [polling, setPolling] = useState(false);

  const selected = sites[selectedIdx] || null;

  const pageTypeRows = useMemo(() => {
    if (!selected?.payload?.page_type_summary) return [];
    const entries = Object.entries(selected.payload.page_type_summary);
    const total = entries.reduce((acc, [, v]) => acc + Number(v || 0), 0);
    return entries
      .sort((a, b) => b[1] - a[1])
      .map(([k, v]) => ({ type: k, count: v, ratio: toPercent(v, total) }));
  }, [selected]);

  const siteFilterOptions = useMemo(() => {
    const found = new Set(COMMON_SITE_OPTIONS);
    for (const item of sites) {
      const siteId = item?.payload?.site_id;
      if (siteId) found.add(siteId);
    }
    for (const s of recentSessions) {
      if (s?.site_id) found.add(s.site_id);
    }
    if (latestSession?.site_id) found.add(latestSession.site_id);
    if (siteFilter) found.add(siteFilter);
    return Array.from(found).sort();
  }, [sites, recentSessions, latestSession, siteFilter]);

  const visibleSessions = useMemo(() => {
    if (!statusFilter) return recentSessions;
    return recentSessions.filter((s) => s.status === statusFilter);
  }, [recentSessions, statusFilter]);

  function ingestFiles(fileList) {
    const files = Array.from(fileList || []).filter((f) => f.name.endsWith('.json'));
    if (!files.length) return;

    Promise.all(
      files.map(
        (file) =>
          new Promise((resolve) => {
            const reader = new FileReader();
            reader.onload = () => {
              try {
                const payload = JSON.parse(String(reader.result || '{}'));
                resolve({
                  id: `${payload.site_id || file.name}-${Date.now()}-${Math.random()}`,
                  label: payload.site_id || file.name,
                  sourceFile: file.name,
                  payload,
                });
              } catch {
                resolve(null);
              }
            };
            reader.readAsText(file);
          })
      )
    ).then((loaded) => {
      const valid = loaded.filter(Boolean);
      if (!valid.length) return;
      setSites((prev) => [...prev, ...valid]);
      setSelectedIdx((prev) => (sites.length ? prev : 0));
    });
  }

  async function fetchSessions() {
    try {
      const latestUrl = new URL('/api/latest', apiBase);
      latestUrl.searchParams.set('db', dbPath);
      if (siteFilter.trim()) latestUrl.searchParams.set('site', siteFilter.trim());

      const sessionsUrl = new URL('/api/sessions', apiBase);
      sessionsUrl.searchParams.set('db', dbPath);
      if (siteFilter.trim()) sessionsUrl.searchParams.set('site', siteFilter.trim());

      const [latestRes, sessionsRes] = await Promise.all([fetch(latestUrl), fetch(sessionsUrl)]);
      const latestJson = await latestRes.json();
      const sessionsJson = await sessionsRes.json();

      if (!latestRes.ok) throw new Error(latestJson.error || 'latest session request failed');
      if (!sessionsRes.ok) throw new Error(sessionsJson.error || 'session list request failed');

      setLatestSession(latestJson.session || null);
      setRecentSessions(Array.isArray(sessionsJson.sessions) ? sessionsJson.sessions : []);
      setTrackerError('');
    } catch (err) {
      setTrackerError(String(err.message || err));
    }
  }

  useEffect(() => {
    if (!polling) return undefined;
    const id = setInterval(fetchSessions, 3000);
    return () => clearInterval(id);
  }, [polling, apiBase, dbPath, siteFilter]);

  return (
    <div className="app-shell">
      <aside className="left-rail">
        <h1>Site Inspector</h1>
        <p className="sub">Load crawler output JSON files to inspect site flows.</p>

        <label className="uploader">
          <input
            type="file"
            accept="application/json,.json"
            multiple
            onChange={(e) => ingestFiles(e.target.files)}
          />
          <span>Load Output JSON</span>
        </label>

        <div className="site-list">
          {sites.map((site, idx) => (
            <button
              key={site.id}
              className={idx === selectedIdx ? 'site-btn active' : 'site-btn'}
              onClick={() => setSelectedIdx(idx)}
            >
              <strong>{site.label}</strong>
              <small>{site.sourceFile}</small>
            </button>
          ))}
          {!sites.length && <p className="hint">No files loaded yet.</p>}
        </div>
      </aside>

      <main className="content">
        <section className="panel">
          <h3>Live Session Tracker</h3>
          <div className="tracker-grid">
            <label>
              API Base
              <input value={apiBase} onChange={(e) => setApiBase(e.target.value)} />
            </label>
            <label>
              DB Path
              <input value={dbPath} onChange={(e) => setDbPath(e.target.value)} />
            </label>
            <label>
              Site Filter
              <select value={siteFilter} onChange={(e) => setSiteFilter(e.target.value)}>
                <option value="">All sites</option>
                {siteFilterOptions.map((site) => (
                  <option value={site} key={site}>
                    {site}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Status Filter
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">All status</option>
                <option value="running">running</option>
                <option value="completed">completed</option>
                <option value="failed">failed</option>
              </select>
            </label>
            <div className="tracker-actions">
              <button onClick={fetchSessions}>Fetch Now</button>
              <button onClick={() => setPolling((p) => !p)}>{polling ? 'Stop Polling' : 'Start Polling'}</button>
            </div>
          </div>

          {trackerError && <p className="tracker-error">{trackerError}</p>}

          {latestSession && (
            <div className="tracker-latest">
              <strong>Latest:</strong>{' '}
              <code>{latestSession.id}</code>{' '}
              <span className={`status ${latestSession.status}`}>{latestSession.status}</span>{' '}
              <span>pages={latestSession.pages_crawled}</span>{' '}
              <span>edges={latestSession.edges_discovered}</span>
            </div>
          )}

          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Session</th>
                  <th>Status</th>
                  <th>Pages</th>
                  <th>Edges</th>
                  <th>Start</th>
                </tr>
              </thead>
              <tbody>
                {visibleSessions.slice(0, 20).map((s) => (
                  <tr key={s.id}>
                    <td><code>{s.id.slice(0, 10)}...</code></td>
                    <td>{s.status}</td>
                    <td>{s.pages_crawled}</td>
                    <td>{s.edges_discovered}</td>
                    <td>{s.start_time}</td>
                  </tr>
                ))}
                {!visibleSessions.length && (
                  <tr>
                    <td colSpan={5}>No sessions loaded. Start API and click Fetch Now.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        {!selected && <div className="empty">Upload one or more output files to begin.</div>}

        {selected && (
          <>
            <header className="hero">
              <div>
                <h2>{selected.payload.site_id}</h2>
                <p>
                  Session: <code>{selected.payload?.crawl_metadata?.session_id || 'n/a'}</code>
                </p>
              </div>
              <div className="pill-row">
                <span className="pill">pages {selected.payload?.crawl_metadata?.pages_crawled ?? 0}</span>
                <span className="pill">edges {selected.payload?.crawl_metadata?.edges_discovered ?? 0}</span>
                <span className="pill">flows {(selected.payload?.flows || []).length}</span>
                <span className="pill warn">warnings {(selected.payload?.validation_warnings || []).length}</span>
              </div>
            </header>

            <section className="panel">
              <h3>Simple User Flows</h3>
              <ul className="flow-list">
                {((selected.payload.user_flow_strings_simple || selected.payload.user_flow_strings || []).slice(0, 15)).map((f, i) => (
                  <li key={`${f}-${i}`}>{f}</li>
                ))}
                {!((selected.payload.user_flow_strings_simple || selected.payload.user_flow_strings || []).length) && (
                  <li>No simple flow strings available.</li>
                )}
              </ul>
            </section>

            <section className="grid-two">
              <div className="panel">
                <h3>Top Flows</h3>
                <div className="scroll">
                  {(selected.payload.flows || []).slice(0, 10).map((flow) => (
                    <article key={flow.flow_id} className="flow-card">
                      <header>
                        <strong>{flow.flow_id}</strong>
                        <span>{flow.strategy}</span>
                      </header>
                      <p>{compactFlow(flow)}</p>
                      <small>avg_weight: {flow.avg_weight}</small>
                    </article>
                  ))}
                </div>
              </div>

              <div className="panel">
                <h3>Page Type Mix</h3>
                <div className="scroll">
                  {pageTypeRows.map((row) => (
                    <div className="type-row" key={row.type}>
                      <span>{row.type}</span>
                      <div className="bar-wrap">
                        <div className="bar" style={{ width: row.ratio }} />
                      </div>
                      <strong>{row.count}</strong>
                    </div>
                  ))}
                  {!pageTypeRows.length && <p>No page type summary available.</p>}
                </div>
              </div>
            </section>

            <section className="grid-two">
              <div className="panel">
                <h3>Templates</h3>
                <div className="scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>Pattern</th>
                        <th>Count</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(selected.payload.templates || []).slice(0, 15).map((t) => (
                        <tr key={t.pattern}>
                          <td><code>{t.pattern}</code></td>
                          <td>{t.count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="panel">
                <h3>Validation Warnings</h3>
                <ul className="warning-list">
                  {(selected.payload.validation_warnings || []).map((w, i) => (
                    <li key={`${w}-${i}`}>{w}</li>
                  ))}
                  {!(selected.payload.validation_warnings || []).length && <li>No warnings.</li>}
                </ul>
              </div>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
