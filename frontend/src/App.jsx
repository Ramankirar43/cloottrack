import { useCallback, useEffect, useMemo, useState } from "react";
import "./style.css";

async function getJson(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `Request failed (${response.status})`);
  return body;
}

function SentimentBar({ positive, negative, neutral }) {
  const total = positive + negative + neutral;
  if (!total) return <div className="sentiment-track empty-track" />;
  return (
    <div className="sentiment-track" aria-label={`${positive} positive, ${negative} negative, ${neutral} neutral`}>
      <span className="positive" style={{ width: `${(positive / total) * 100}%` }} />
      <span className="negative" style={{ width: `${(negative / total) * 100}%` }} />
      <span className="neutral" style={{ width: `${(neutral / total) * 100}%` }} />
    </div>
  );
}

function formatMonth(month) {
  return new Date(`${month}-01T00:00:00`).toLocaleDateString(undefined, {
    month: "short",
    year: "numeric",
  });
}

export default function App() {
  const [dashboard, setDashboard] = useState(null);
  const [appStatus, setAppStatus] = useState(null);
  const [selectedTheme, setSelectedTheme] = useState("");
  const [selectedSubTheme, setSelectedSubTheme] = useState("");
  const [filters, setFilters] = useState({ city: "", platform: "", month: "", rating: "" });
  const [reviewPage, setReviewPage] = useState(1);
  const [reviewData, setReviewData] = useState({ results: [], total: 0 });
  const [reviewsLoading, setReviewsLoading] = useState(false);
  const [pageError, setPageError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadMessage, setUploadMessage] = useState("");

  const refresh = useCallback(async () => {
    const [statusData, dashboardData] = await Promise.all([
      getJson("/api/status"),
      getJson("/api/dashboard"),
    ]);
    setAppStatus(statusData);
    setDashboard(dashboardData);
    setPageError("");
  }, []);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const [statusData, dashboardData] = await Promise.all([
          getJson("/api/status"),
          getJson("/api/dashboard"),
        ]);
        if (active) {
          setAppStatus(statusData);
          setDashboard(dashboardData);
          setPageError("");
        }
      } catch (error) {
        if (active) setPageError(error.message);
      }
    };
    load();
    const interval = window.setInterval(load, 5000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (!selectedTheme) {
      setReviewData({ results: [], total: 0 });
      return undefined;
    }

    const controller = new AbortController();
    const params = new URLSearchParams({ theme: selectedTheme, page: String(reviewPage) });
    if (selectedSubTheme) params.set("sub_theme", selectedSubTheme);
    Object.entries(filters).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });
    setReviewsLoading(true);
    getJson(`/api/reviews?${params}`, { signal: controller.signal })
      .then(setReviewData)
      .catch((error) => {
        if (error.name !== "AbortError") setPageError(error.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setReviewsLoading(false);
      });
    return () => controller.abort();
  }, [selectedTheme, selectedSubTheme, filters, reviewPage]);

  const maxMonth = useMemo(
    () => Math.max(1, ...(dashboard?.monthly_trend || []).map((item) => item.total)),
    [dashboard],
  );

  async function handleUpload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = form.elements.file.files[0];
    if (!file) return;
    setUploading(true);
    setUploadMessage("");
    setPageError("");
    const formData = new FormData();
    formData.append("file", file);
    try {
      const result = await getJson("/api/import", { method: "POST", body: formData });
      setUploadMessage(`${result.review_count} reviews imported. Analysis is queued.`);
      await refresh();
    } catch (error) {
      setPageError(error.message);
    } finally {
      setUploading(false);
      form.reset();
    }
  }

  function chooseTheme(theme, subTheme = "") {
    setSelectedTheme(theme);
    setSelectedSubTheme(subTheme);
    setReviewPage(1);
    document.getElementById("reviews")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function updateFilter(key, value) {
    setFilters((current) => ({ ...current, [key]: value }));
    setReviewPage(1);
  }

  const isProcessing = appStatus?.status === "queued" || appStatus?.status === "processing";
  const hasData = Boolean(dashboard?.total_reviews);

  return (
    <main className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Review Lens home">
          <span className="brand-mark">R</span>
          <span>review<span className="brand-light">lens</span></span>
        </a>
        <div className="topbar-right">
          <span className="live-indicator"><i /> {isProcessing ? "Analyzing reviews" : "Workspace"}</span>
          <a className="export-link" href="/api/export/labels.csv">Export labels <span aria-hidden="true">↓</span></a>
        </div>
      </header>

      <section className="page-heading">
        <div>
          <p className="eyebrow">CUSTOMER VOICE / OVERVIEW</p>
          <h1>Review insights</h1>
          <p className="heading-copy">Understand what customers love, and where the experience falls short.</p>
        </div>
        <form className="import-form" onSubmit={handleUpload}>
          <label className="file-button">
            <input name="file" type="file" accept=".csv,text/csv" required />
            <span aria-hidden="true">↑</span> Choose CSV
          </label>
          <button type="submit" disabled={uploading}>{uploading ? "Importing…" : "Import reviews"}</button>
        </form>
      </section>

      {!appStatus?.llm_configured && (
        <div className="notice warning">
          <strong>Analysis needs an API key.</strong>
          <span>{appStatus?.message || "Configure GROQ_API_KEY or OPENAI_API_KEY in starter/.env. You can still import reviews."}</span>
        </div>
      )}
      {isProcessing && (
        <div className="notice processing">
          <span className="spinner" />
          <span><strong>Analyzing your reviews</strong> — themes and sentiment will appear here when processing finishes.</span>
        </div>
      )}
      {appStatus?.status === "failed" && (
        <div className="notice error"><strong>Analysis failed.</strong><span>{appStatus.message}</span></div>
      )}
      {appStatus?.status === "partial" && (
        <div className="notice warning"><strong>Analysis partially completed.</strong><span>{appStatus.message}</span></div>
      )}
      {uploadMessage && <div className="notice success">{uploadMessage}</div>}
      {pageError && <div className="notice error"><strong>Something went wrong.</strong><span>{pageError}</span></div>}

      <section className="metric-row" aria-label="Review summary">
        <article className="metric-card">
          <span className="metric-label">REVIEWS ANALYZED</span>
          <strong>{dashboard?.total_reviews ?? "—"}</strong>
          <span className="metric-foot">{appStatus?.review_count ? `${appStatus.review_count} in latest import` : "Import a CSV to get started"}</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">CUSTOMER THEMES</span>
          <strong>{dashboard?.themes?.filter((theme) => theme.name !== "NONE").length ?? "—"}</strong>
          <span className="metric-foot">Discovered from review content</span>
        </article>
        <article className="metric-card">
          <span className="metric-label">MOST DISCUSSED</span>
          <strong className="metric-theme">{dashboard?.themes?.find((theme) => theme.name !== "NONE")?.name || "—"}</strong>
          <span className="metric-foot">By number of review mentions</span>
        </article>
      </section>

      <section className="content-grid">
        <div className="panel themes-panel">
          <div className="panel-heading">
            <div><p className="eyebrow">WHAT CUSTOMERS TALK ABOUT</p><h2>Themes</h2></div>
            <span className="count-pill">{dashboard?.themes?.filter((theme) => theme.name !== "NONE").length || 0}</span>
          </div>
          {!hasData && !isProcessing ? (
            <div className="empty-state">
              <span className="empty-icon">✳</span>
              <h3>No reviews yet</h3>
              <p>Upload a CSV to see customer themes and sentiment.</p>
            </div>
          ) : (
            <div className="theme-list">
              {(dashboard?.themes || []).filter((theme) => theme.name !== "NONE").map((theme, index) => (
                <article className={`theme-item ${selectedTheme === theme.name ? "selected" : ""}`} key={theme.name}>
                  <button className="theme-select" onClick={() => chooseTheme(theme.name)} aria-label={`View ${theme.name} reviews`}>
                    <span className={`theme-index tint-${index % 5}`}>{String(index + 1).padStart(2, "0")}</span>
                    <span className="theme-main">
                      <span className="theme-name">{theme.name}</span>
                      <span className="theme-subtitle">{theme.sub_themes.length} sub-themes</span>
                    </span>
                    <span className="theme-total">{theme.total}<small> reviews</small></span>
                    <span className="chevron">›</span>
                  </button>
                  <div className="theme-bar-wrap"><SentimentBar positive={theme.positive} negative={theme.negative} neutral={theme.neutral} /></div>
                  <div className="subtheme-list">
                    {theme.sub_themes.map((subTheme) => (
                      <button
                        key={subTheme.name}
                        className="subtheme-button"
                        onClick={() => chooseTheme(theme.name, subTheme.name)}
                      >
                        <span>{subTheme.name}</span><span>{subTheme.total}</span>
                      </button>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          )}
        </div>

        <aside className="panel trend-panel">
          <div className="panel-heading">
            <div><p className="eyebrow">THE BIG PICTURE</p><h2>Review activity</h2></div>
            <span className="trend-symbol">↗</span>
          </div>
          <p className="panel-copy">Monthly review volume</p>
          {dashboard?.monthly_trend?.length ? (
            <div className="trend-chart" role="img" aria-label="Monthly review counts">
              {dashboard.monthly_trend.map((item) => (
                <div className="trend-column" key={item.month}>
                  <span className="trend-value">{item.total}</span>
                  <div className="trend-track"><span style={{ height: `${Math.max(8, (item.total / maxMonth) * 100)}%` }} /></div>
                  <span className="trend-month">{formatMonth(item.month)}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="trend-empty">Monthly activity will appear after analysis.</div>
          )}
          <div className="trend-note"><span className="trend-dot" /> Reviews per month</div>
          <div className="sentiment-legend">
            <span><i className="positive" /> Positive</span>
            <span><i className="negative" /> Negative</span>
            <span><i className="neutral" /> Neutral</span>
          </div>
        </aside>
      </section>

      <section className="panel review-panel" id="reviews">
        <div className="panel-heading review-heading">
          <div>
            <p className="eyebrow">THE VOICE BEHIND THE NUMBERS</p>
            <h2>{selectedTheme || "Review explorer"}{selectedSubTheme ? <span className="heading-muted"> / {selectedSubTheme}</span> : ""}</h2>
          </div>
          {selectedTheme && <span className="count-pill">{reviewData.total} reviews</span>}
        </div>
        <div className="filters">
          <label>City<select value={filters.city} onChange={(event) => updateFilter("city", event.target.value)}>
            <option value="">All cities</option>{(dashboard?.filters?.cities || []).map((city) => <option key={city}>{city}</option>)}
          </select></label>
          <label>Platform<select value={filters.platform} onChange={(event) => updateFilter("platform", event.target.value)}>
            <option value="">All platforms</option>{(dashboard?.filters?.platforms || []).map((platform) => <option key={platform}>{platform}</option>)}
          </select></label>
          <label>Month<select value={filters.month} onChange={(event) => updateFilter("month", event.target.value)}>
            <option value="">All months</option>{(dashboard?.monthly_trend || []).map((item) => <option key={item.month} value={item.month}>{formatMonth(item.month)}</option>)}
          </select></label>
          <label>Rating<select value={filters.rating} onChange={(event) => updateFilter("rating", event.target.value)}>
            <option value="">Any rating</option>{(dashboard?.filters?.ratings || []).map((rating) => <option key={rating} value={rating}>{rating} stars</option>)}
          </select></label>
          {(filters.city || filters.platform || filters.month || filters.rating || selectedSubTheme) && (
            <button className="clear-filters" onClick={() => { setFilters({ city: "", platform: "", month: "", rating: "" }); setSelectedSubTheme(""); setReviewPage(1); }}>
              Clear filters
            </button>
          )}
        </div>
        {!selectedTheme ? (
          <div className="review-placeholder">Choose a theme above to read the reviews behind it.</div>
        ) : reviewsLoading ? (
          <div className="review-placeholder"><span className="spinner" /> Loading reviews…</div>
        ) : reviewData.results.length ? (
          <div className="review-list">
            {reviewData.results.map((review) => (
              <article className="review-card" key={`${review.review_id}-${review.theme}`}>
                <div className="review-card-top">
                  <div className="review-meta"><span className="review-id">{review.review_id}</span><span>{formatMonth(review.date.slice(0, 7))} {review.date.slice(8, 10)}</span><span>{review.city}</span><span>{review.platform}</span></div>
                  <span className={`sentiment-badge ${review.sentiment}`}>{review.sentiment}</span>
                </div>
                <p className="review-text">{review.review_text || <em>No written review text.</em>}</p>
                <div className="review-card-bottom"><span>{review.rating} ★</span><span>{review.sub_theme}</span></div>
              </article>
            ))}
          </div>
        ) : (
          <div className="review-placeholder">No reviews match these filters.</div>
        )}
        {selectedTheme && reviewData.total > reviewData.page_size && (
          <div className="pagination">
            <span>Page {reviewPage} of {Math.ceil(reviewData.total / reviewData.page_size)}</span>
            <div>
              <button disabled={reviewPage <= 1} onClick={() => setReviewPage((page) => page - 1)}>Previous</button>
              <button disabled={reviewPage * reviewData.page_size >= reviewData.total} onClick={() => setReviewPage((page) => page + 1)}>Next</button>
            </div>
          </div>
        )}
      </section>

      <footer className="footer"><span>REVIEWLENS</span><span>Insights from every customer voice.</span><a href="/api/export/labels.csv">Download label data</a></footer>
    </main>
  );
}
