import { mountPaperScene } from './scene.js';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const state = { papers: [], passages: 0, evaluation: [], benchmark: null, scores: [], toastTimer: null, currentQuestion: '', currentResult: null, selectedPapers: new Set(), reading: readLocal('papertrail-reading', {}), notebook: readLocal('papertrail-notebook', []) };

function readLocal(key, fallback) {
  try { const value = JSON.parse(localStorage.getItem(key)); return value ?? fallback; } catch { return fallback; }
}

function saveLocal(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { toast('Browser storage is full. Export your notebook to keep a backup.', 'error'); } }

function escapeHTML(value = '') {
  return String(value).replace(/[&<>"']/g, character => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character]));
}

async function api(path, options = {}) {
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error('Could not reach PaperTrail. Start the local server, then reload this page.'); }
  let data;
  try { data = await response.json(); }
  catch { throw new Error(`PaperTrail returned an unreadable response (${response.status}).`); }
  if (!response.ok) throw new Error(data.detail || data.error || `Request failed (${response.status}).`);
  return data;
}

function toast(message, kind = '') {
  const el = $('#toast');
  clearTimeout(state.toastTimer);
  el.textContent = message;
  el.className = `toast show ${kind}`;
  state.toastTimer = setTimeout(() => { el.className = 'toast'; }, 4200);
}

function setBusy(button, busy, loadingText = 'Working…') {
  if (!button.dataset.label) button.dataset.label = button.textContent.trim();
  button.disabled = busy;
  button.innerHTML = busy ? `<span class="loading-line">${escapeHTML(loadingText)}</span>` : `${escapeHTML(button.dataset.label)} <span aria-hidden="true">↗</span>`;
}

function updateThemeButton() {
  const dark = document.documentElement.dataset.theme === 'dark';
  const button = $('#theme-toggle');
  button.setAttribute('aria-label', `Switch to ${dark ? 'light' : 'dark'} mode`);
  button.title = `Switch to ${dark ? 'light' : 'dark'} mode`;
  button.innerHTML = `<span aria-hidden="true">${dark ? '☀' : '☾'}</span>`;
}

function renderPapers(papers) {
  state.papers = papers;
  state.passages = papers.reduce((sum, paper) => sum + Number(paper.chunk_count || 0), 0);
  $('#paper-count').textContent = papers.length;
  $('#passage-count').textContent = state.passages.toLocaleString();
  $('#paper-list-count').textContent = `${papers.length} PAPER${papers.length === 1 ? '' : 'S'}`;
  const list = $('#paper-list');
  if (!papers.length) {
    list.innerHTML = '<div class="empty-library"><span class="empty-library-icon">▤</span><b>No papers in this collection yet.</b><p>Upload a few papers to enable grounded local search and comparison.</p></div>';
    return;
  }
  const query = ($('#library-search')?.value || '').trim().toLowerCase();
  const visible = papers.filter(paper => `${paper.title} ${paper.filename}`.toLowerCase().includes(query));
  list.innerHTML = visible.length ? visible.map((paper, index) => `<article class="paper-row"><label class="compare-select" title="Select for comparison"><input type="checkbox" data-compare-paper="${escapeHTML(paper.id)}" ${state.selectedPapers.has(paper.id) ? 'checked' : ''} aria-label="Select ${escapeHTML(paper.title)} for comparison"></label><span class="paper-index">${String(index + 1).padStart(2, '0')}</span><div class="paper-details"><h4>${escapeHTML(paper.title)}</h4><p>${escapeHTML(paper.filename)} · ${Number(paper.page_count)} pages · ${Number(paper.chunk_count)} passages</p><select class="reading-state" data-reading-paper="${escapeHTML(paper.id)}" aria-label="Reading status for ${escapeHTML(paper.title)}"><option value="to-read" ${state.reading[paper.id] !== 'reading' && state.reading[paper.id] !== 'read' ? 'selected' : ''}>To read</option><option value="reading" ${state.reading[paper.id] === 'reading' ? 'selected' : ''}>Reading</option><option value="read" ${state.reading[paper.id] === 'read' ? 'selected' : ''}>Read</option></select></div><button class="paper-remove" data-remove-paper="${escapeHTML(paper.id)}" aria-label="Remove ${escapeHTML(paper.title)}">Remove</button></article>`).join('') : '<div class="empty-library"><b>No matching papers.</b><p>Try another title or filename.</p></div>';
  renderCompareTray();
}

function renderCompareTray() {
  const tray = $('#compare-tray');
  if (!tray) return;
  tray.hidden = state.selectedPapers.size < 2;
  $('#compare-count').textContent = `${state.selectedPapers.size} selected`;
  $('#compare-papers').disabled = state.selectedPapers.size < 2;
}

async function loadPapers() {
  try { renderPapers(await api('/api/papers')); }
  catch (error) { toast(error.message, 'error'); }
}

function renderEvidence(sources = []) {
  if (!sources.length) return '<p class="evidence-text">No source passages were returned for this question.</p>';
  return sources.map((source, index) => {
    const filename = String(source.filename || '').toLowerCase();
    const location = source.page && filename.endsWith('.pdf') ? `p. ${source.page}` : source.page && filename.endsWith('.pptx') ? `slide ${source.page}` : '';
    const meta = [source.section || 'Paper text', location, source.published || ''].filter(Boolean).join(' · ');
    const sourceHref = source.source_url || source.url;
    const link = sourceHref ? `<a class="evidence-link" href="${escapeHTML(sourceHref)}" target="_blank" rel="noreferrer">${source.source_url ? (filename.endsWith('.pdf') ? 'Open cited PDF page' : 'Download source document') : 'Open arXiv source'} ↗</a>` : '';
    const signals = [source.dense_score != null ? `VECTOR ${Number(source.dense_score).toFixed(2)}` : '', source.keyword_score != null ? 'LEXICAL MATCH' : '', source.rrf_score != null ? `RRF ${Number(source.rrf_score).toFixed(4)}` : '', source.score != null ? `FUSED ${Number(source.score).toFixed(2)}` : ''].filter(Boolean);
    const signalMarkup = signals.length ? `<div class="evidence-signals">${signals.map(signal => `<span>${escapeHTML(signal)}</span>`).join('')}</div>` : '';
    const passage = [source.paper_id ? `<span class="passage-id" title="${escapeHTML(source.paper_id)}">PAPER ${escapeHTML(source.paper_id.slice(0, 8))}</span>` : '', source.chunk_id ? `<span class="passage-id" title="${escapeHTML(source.chunk_id)}">CHUNK ${escapeHTML(source.chunk_id.slice(0, 10))}</span>` : ''].join('');
    return `<article class="evidence-card" id="evidence-${index + 1}"><h4><span class="cite">[${index + 1}]</span> ${escapeHTML(source.title || 'Untitled paper')}</h4><p class="evidence-meta">${escapeHTML(meta)}</p>${passage}${signalMarkup}<p class="evidence-text">${escapeHTML(source.text || '').slice(0, 850)}</p>${link}</article>`;
  }).join('');
}

function renderTrace(trace = []) {
  return trace.map((step, index) => {
    const tokens = Number(step.prompt_tokens || 0) + Number(step.output_tokens || 0);
    const metrics = `${Number(step.result_count || 0)} result${Number(step.result_count || 0) === 1 ? '' : 's'}${step.latency_ms ? ` · ${Number(step.latency_ms)}ms` : ''}${tokens ? ` · ${tokens} tokens` : ''}`;
    return `<div class="trace-row"><span class="trace-index">${String(index + 1).padStart(2, '0')}</span><div><div class="trace-name">${escapeHTML(step.tool || step.kind || 'agent step')}</div>${step.reason ? `<div class="trace-reason">${escapeHTML(step.reason)}</div>` : ''}<div class="trace-query">${escapeHTML(step.query || '')} · ${metrics}</div></div></div>`;
  }).join('') || '<p class="evidence-text">No route steps were recorded.</p>';
}

function renderAnswer(result) {
  const answer = $('#answer-area');
  state.currentResult = result;
  const coverage = (result.evidence_coverage || []).map(item => {
    const sourceIndex = (result.sources || []).findIndex(source => source.paper_id === item.paper_id);
    const jump = item.covered && sourceIndex >= 0 ? `<a href="#evidence-${sourceIndex + 1}" aria-label="View ${escapeHTML(item.title)} evidence">↗</a>` : '';
    return `<div class="coverage-item ${item.covered ? 'covered' : 'gap'}"><span>${item.covered ? '✓' : '!'}</span><div><b>${escapeHTML(item.title)}</b><small>${escapeHTML(item.section)} evidence · ${item.covered ? `${item.chunk_ids.length} passage${item.chunk_ids.length === 1 ? '' : 's'}` : 'not found'}</small></div>${jump}</div>`;
  }).join('');
  const coveragePanel = coverage ? `<section class="coverage-panel"><div class="coverage-head"><b>Evidence coverage</b><span>${(result.evidence_gaps || []).length ? `${result.evidence_gaps.length} GAP${result.evidence_gaps.length === 1 ? '' : 'S'}` : 'ALL REQUIREMENTS FOUND'}</span></div>${coverage}</section>` : '';
  const provider = ({ lyzr: 'Gemini route → Lyzr synthesis', gemini: 'Gemini route + synthesis', gemini_fallback: 'Lyzr unavailable · Gemini fallback', evidence_only: 'Evidence only · model unavailable' })[result.synthesis_provider] || 'Grounded synthesis';
  const saved = state.notebook.some(item => item.question === state.currentQuestion && item.answer === result.answer);
  answer.innerHTML = `<section class="result-block"><div class="result-header"><h3>Grounded answer</h3><div class="answer-actions"><span class="result-meta">${escapeHTML(provider)} · ${Number(result.tool_calls || 0)} retrieval calls · ${(Number(result.latency_ms || 0) / 1000).toFixed(1)} sec</span><button class="button button-outline" id="save-answer" type="button" ${saved ? 'disabled' : ''}>${saved ? 'Saved to notebook' : 'Save answer'}</button><button class="button button-outline" id="download-answer" type="button">Export Markdown</button></div></div>${coveragePanel}<div class="answer-copy">${escapeHTML(result.answer || 'No answer text returned.')}</div><div class="result-grid"><section class="evidence-stack"><div class="stack-title"><span>Source passages</span><span>${(result.sources || []).length} SOURCES</span></div>${renderEvidence(result.sources || [])}</section><section class="trace-stack"><div class="stack-title"><span>Agent trace</span><span>MAX 5 CALLS</span></div>${renderTrace(result.trace || [])}</section></div></section>`;
  $('#save-answer')?.addEventListener('click', saveCurrentAnswer);
  $('#download-answer')?.addEventListener('click', () => downloadMarkdown(`${state.currentQuestion}\n\n${result.answer}${sourceMarkdown(result.sources || [])}`, 'papertrail-research-answer.md'));
  answer.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'nearest' });
}

function sourceMarkdown(sources) {
  if (!sources.length) return '\n\n## Sources\nNo source passages returned.';
  return `\n\n## Evidence sources\n${sources.map((source, index) => {
    const location = source.page ? (String(source.filename || '').toLowerCase().endsWith('.pptx') ? `slide ${source.page}` : `p. ${source.page}`) : source.section || 'source';
    return `\n### [${index + 1}] ${source.title || 'Untitled source'} — ${location}\n${source.section || ''}\n\n> ${(source.text || '').replaceAll('\n', ' ').slice(0, 1000)}\n\nPaper ID: ${source.paper_id || 'external'} · Chunk ID: ${source.chunk_id || 'n/a'}${source.source_url ? ` · [Open source](${source.source_url})` : source.url ? ` · [Open source](${source.url})` : ''}`;
  }).join('\n')}`;
}

function downloadMarkdown(text, filename) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
  link.download = filename; link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function saveCurrentAnswer() {
  if (!state.currentResult || !state.currentQuestion) return;
  if (state.notebook.some(item => item.question === state.currentQuestion && item.answer === state.currentResult.answer)) return;
  state.notebook.unshift({ id: crypto.randomUUID(), question: state.currentQuestion, answer: state.currentResult.answer || '', sources: state.currentResult.sources || [], saved_at: new Date().toISOString(), note: '' });
  saveLocal('papertrail-notebook', state.notebook);
  renderNotebook(); renderAnswer(state.currentResult); toast('Answer and source passages saved to your notebook.', 'success');
}

function renderNotebook() {
  const list = $('#notebook-list');
  if (!list) return;
  $('#notebook-count').textContent = `${state.notebook.length} saved answer${state.notebook.length === 1 ? '' : 's'}`;
  list.innerHTML = state.notebook.length ? state.notebook.map(item => `<article class="notebook-entry"><div class="notebook-entry-head"><div><span class="panel-kicker">SAVED / ${new Date(item.saved_at).toLocaleDateString()}</span><h3>${escapeHTML(item.question)}</h3></div><div class="notebook-entry-actions"><button class="button button-outline" data-export-note="${escapeHTML(item.id)}">Export</button><button class="paper-remove" data-delete-note="${escapeHTML(item.id)}">Remove</button></div></div><p class="notebook-answer">${escapeHTML(item.answer).slice(0, 950)}${item.answer.length > 950 ? '…' : ''}</p><details class="notebook-sources"><summary>${(item.sources || []).length} cited source passages</summary>${renderEvidence(item.sources || [])}</details><label class="note-label">Your research note<textarea data-note-id="${escapeHTML(item.id)}" rows="2" placeholder="Add a thought, follow-up, or limitation">${escapeHTML(item.note || '')}</textarea></label></article>`).join('') : '<div class="empty-activity">Save a grounded answer to keep its source passages and citations here.</div>';
}

function renderRuns(runs) {
  const list = $('#activity-list');
  if (!runs.length) {
    list.innerHTML = '<div class="empty-activity">Runs and tool choices will be recorded here after your first question.</div>';
    return;
  }
  list.innerHTML = runs.map(run => {
    let trace = [];
    try { trace = JSON.parse(run.trace_json || '[]'); } catch { /* no trace */ }
    const route = trace.filter(item => item.kind === 'tool').map(item => item.tool).join(' → ') || 'no retrieval route';
    return `<article class="activity-row"><span class="activity-question">${escapeHTML(run.question)}</span><span class="activity-tools">${escapeHTML(route)}</span><span class="activity-calls">${Number(run.tool_calls || 0)} CALLS</span><time class="activity-time">${Number(run.latency_ms || 0) / 1000 | 0}s</time></article>`;
  }).join('');
}

async function loadRuns() {
  try { renderRuns(await api('/api/runs')); }
  catch { /* the main workspace remains usable */ }
}

async function checkHealth() {
  const pill = $('#system-status');
  const label = $('#system-status-text');
  try {
    const health = await api('/api/health');
    const configured = health.google_key_configured;
    const stackReady = health.retrieval_stack_ready;
    label.textContent = configured ? (health.lyzr_configured ? `Gemini + Lyzr · ${health.model}` : `Gemini ready · add Lyzr agent`) : stackReady ? 'Local index ready · Gemini key missing' : 'Backend setup needed';
    pill.classList.toggle('offline', !configured || !stackReady);
    pill.title = stackReady ? (configured ? (health.lyzr_configured ? 'Gemini routes queries; Lyzr synthesizes answers from retrieved evidence.' : 'Gemini is ready. Add LYZR_API_KEY and LYZR_AGENT_ID to backend/.env to enable Lyzr synthesis.') : 'Local retrieval is ready. Configure GOOGLE_API_KEY in backend/.env.') : `Install backend requirements. Missing dependency: ${health.missing_dependency || 'retrieval stack'}`;
  } catch {
    label.textContent = 'Backend offline · start PaperTrail';
    pill.classList.add('offline');
  }
}

async function uploadFiles(files) {
  const status = $('#upload-status');
  const supported = [...files].filter(file => /\.(pdf|docx|pptx|txt|md|csv)$/i.test(file.name));
  if (!supported.length) { toast('Choose PDF, DOCX, PPTX, TXT, Markdown, or CSV files.', 'error'); return; }
  for (let index = 0; index < supported.length; index++) {
    const file = supported[index];
    status.textContent = `Indexing ${index + 1}/${supported.length} · ${file.name}`;
    const body = new FormData(); body.append('file', file);
    try {
      const result = await api('/api/papers', { method: 'POST', body });
      toast(`Indexed “${result.title}” · ${result.chunk_count} passages`, 'success');
    } catch (error) {
      toast(`${file.name}: ${error.message}`, 'error');
    }
  }
  status.textContent = 'PDF · DOCX · PPTX · TXT · MD · CSV · 35 MB max';
  $('#paper-files').value = '';
  await loadPapers();
}

function csvCell(value) { return `"${String(value ?? '').replaceAll('"', '""')}"`; }

function benchmarkTemplate() {
  const titles = state.papers.map(paper => paper.title);
  if (!titles.length) { toast('Index some papers first so the template uses your corpus.', 'error'); return; }
  const rows = [['category', 'question', 'expected_answer']];
  const factPrompts = [
    'What research problem does this paper address?', 'What is the paper’s main contribution?',
    'Which method or model does the paper propose?', 'What dataset or data source does the paper use?',
    'How does the paper evaluate its method?', 'What metric is used to report the main result?',
    'What baseline does the paper compare against?', 'What is one reported limitation?',
    'What is the key finding in the results section?', 'What future work do the authors identify?'
  ];
  for (let i = 0; i < 10; i++) rows.push(['fact', `${factPrompts[i]} Focus on: ${titles[i % titles.length]}`, '']);
  for (let i = 0; i < 10; i++) {
    const first = titles[i % titles.length], second = titles[(i + 1) % titles.length] || first;
    const prompts = ['Compare the research questions in', 'How do the proposed methods differ in', 'Compare the evaluation setup used by', 'Which paper gives stronger evidence for its central claim, and why?', 'How do the datasets and populations differ between', 'Compare the baselines used by', 'What assumptions differ between', 'How do the reported limitations compare for', 'Compare the principal results reported by', 'What complementary strengths do the papers have?'];
    rows.push(['comparison', `${prompts[i]} “${first}” and “${second}”`, '']);
  }
  const topic = titles[0];
  const outsidePrompts = ['Find a recent arXiv paper that extends', 'Find new work that challenges the approach in', 'What recent papers cite or build on', 'Search for a newer benchmark related to', 'Find recent work on the main method in', 'Search arXiv for a recent alternative to', 'Find a new paper on the limitations discussed in', 'What recent studies examine the evaluation problem in', 'Find recent work that compares methods like those in', 'Search for the latest evidence related to'];
  for (let i = 0; i < 10; i++) rows.push(['new_literature', `${outsidePrompts[i]} “${topic}” and compare it with the indexed paper.`, '']);
  const text = rows.map(row => row.map(csvCell).join(',')).join('\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
  link.download = 'papertrail-30-question-benchmark-template.csv';
  link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  toast('Downloaded a 30-question template based on your indexed papers.', 'success');
}

function parseCSV(text) {
  const rows = [];
  let row = [], cell = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === '"' && quoted && text[i + 1] === '"') { cell += '"'; i++; }
    else if (char === '"') quoted = !quoted;
    else if (char === ',' && !quoted) { row.push(cell); cell = ''; }
    else if ((char === '\n' || char === '\r') && !quoted) {
      if (char === '\r' && text[i + 1] === '\n') i++;
      row.push(cell); if (row.some(value => value.trim())) rows.push(row); row = []; cell = '';
    } else cell += char;
  }
  row.push(cell); if (row.some(value => value.trim())) rows.push(row);
  if (!rows.length) return [];
  const headers = rows.shift().map(value => value.trim().toLowerCase());
  const questionIndex = headers.indexOf('question');
  if (questionIndex < 0) throw new Error('CSV needs a “question” column.');
  return rows.map(values => ({ question: (values[questionIndex] || '').trim(), category: (values[headers.indexOf('category')] || '').trim(), expected_answer: (values[headers.indexOf('expected_answer')] || '').trim() })).filter(item => item.question).slice(0, 30);
}

function renderEvaluation(result) {
  state.benchmark = result;
  state.scores = result.results.map(() => ({ baseline: false, agent: false }));
  const target = $('#eval-results');
  const summary = result.summary || {};
  const avg = value => `${(Number(value || 0) / 1000).toFixed(1)}s`;
  const routes = Object.entries(summary.agent_route_counts || {}).map(([route, count]) => `<span class="eval-route-chip">${escapeHTML(route)} <b>${Number(count)}</b></span>`).join('');
  const rows = result.results.map((row, i) => {
    const route = (row.agent_route || []).join(' → ') || 'No retrieval route';
    const expected = row.expected_answer ? `<details class="expected-answer"><summary>Expected answer</summary><p>${escapeHTML(row.expected_answer)}</p></details>` : '<span class="missing-expected">No reference answer supplied</span>';
    return `<tr><td><b>${escapeHTML(row.category || `Q${i + 1}`)}</b><br>${escapeHTML(row.question)}${expected}</td><td><p class="eval-answer">${escapeHTML((row.baseline?.answer || '').slice(0, 360))}</p><span class="eval-row-meta">Local search · ${(row.baseline?.sources || []).length} sources</span></td><td><p class="eval-answer">${escapeHTML((row.agent?.answer || '').slice(0, 360))}</p><span class="eval-row-meta">${escapeHTML(route)} · ${(row.agent?.sources || []).length} sources</span></td><td><button class="eval-mark" data-score-row="${i}" data-target="baseline" aria-pressed="false">Baseline ✓</button><button class="eval-mark" data-score-row="${i}" data-target="agent" aria-pressed="false">Agent ✓</button></td></tr>`;
  }).join('');
  target.innerHTML = `<div class="eval-summary"><div class="eval-metric"><span>Questions</span><b>${Number(result.count)}</b></div><div class="eval-metric"><span>Baseline latency</span><b>${avg(summary.baseline_mean_latency_ms)}</b></div><div class="eval-metric"><span>Agent latency</span><b>${avg(summary.agent_mean_latency_ms)}</b></div><div class="eval-metric"><span>Agent mean calls</span><b>${Number(summary.agent_mean_tool_calls || 0).toFixed(1)}</b></div></div><div class="eval-summary"><div class="eval-metric"><span>Baseline prompt tokens</span><b>${Number(summary.baseline_prompt_tokens || 0).toLocaleString()}</b></div><div class="eval-metric"><span>Agent prompt tokens</span><b>${Number(summary.agent_prompt_tokens || 0).toLocaleString()}</b></div><div class="eval-metric"><span>Baseline output tokens</span><b>${Number(summary.baseline_output_tokens || 0).toLocaleString()}</b></div><div class="eval-metric"><span>Agent output tokens</span><b>${Number(summary.agent_output_tokens || 0).toLocaleString()}</b></div></div><div class="eval-route-summary"><b>Agent route choices</b>${routes || '<span>No route data recorded</span>'}</div><div class="eval-table-wrap"><table class="eval-table"><thead><tr><th>Question / reference</th><th>Plain retrieval</th><th>Agent · route and evidence</th><th>Hand score</th></tr></thead><tbody>${rows}</tbody></table></div><button class="button button-outline" id="export-evaluation" style="margin-top:10px">Export run and scores</button>`;
}

async function runEvaluation() {
  if (!state.evaluation.length) return;
  const button = $('#run-evaluation');
  const target = $('#eval-results');
  setBusy(button, true, `Running ${state.evaluation.length} question pairs…`);
  target.innerHTML = '<div class="loading-line">Running the baseline and bounded agent for each imported question. The first embedding call may download the model.</div>';
  try {
    const result = await api('/api/evaluate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ questions: state.evaluation }) });
    renderEvaluation(result);
    toast(`Completed ${result.count} baseline/agent comparisons.`, 'success');
  } catch (error) {
    target.innerHTML = `<p class="evidence-text">${escapeHTML(error.message)}</p>`;
    toast(error.message, 'error');
  } finally { setBusy(button, false, 'Run comparison'); }
}

function setupInteractions() {
  updateThemeButton();
  $('#theme-toggle').addEventListener('click', () => {
    const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('papertrail-theme', theme); } catch { /* Theme still changes for this page view. */ }
    updateThemeButton();
  });
  $('#ask-form').addEventListener('submit', async event => {
    event.preventDefault();
    const question = $('#question-input').value.trim();
    if (!question) return;
    const button = $('#ask-button');
    setBusy(button, true, 'Following the evidence…');
    $('#answer-area').innerHTML = '<div class="empty-answer"><span class="loading-line">Routing to the evidence</span></div>';
    try {
      state.currentQuestion = question;
      const result = await api('/api/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question }) });
      renderAnswer(result); await loadRuns();
      $('#activity').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (error) {
      $('#answer-area').innerHTML = `<div class="empty-answer"><div class="answer-glyph">!</div><div><b>That run did not complete.</b><span>${escapeHTML(error.message)}</span></div></div>`;
      toast(error.message, 'error');
    } finally { setBusy(button, false, 'Trace the evidence'); }
  });
  $$('.prompt-chip').forEach(button => button.addEventListener('click', () => {
    $('#question-input').value = button.dataset.prompt || '';
    $('#question-input').focus();
    $('#question-input').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }));
  $('#choose-files').addEventListener('click', () => $('#paper-files').click());
  $('#paper-files').addEventListener('change', event => uploadFiles(event.target.files));
  const uploadCard = $('#upload-card');
  ['dragenter', 'dragover'].forEach(name => uploadCard.addEventListener(name, event => { event.preventDefault(); uploadCard.classList.add('dragging'); }));
  ['dragleave', 'drop'].forEach(name => uploadCard.addEventListener(name, event => { event.preventDefault(); uploadCard.classList.remove('dragging'); }));
  uploadCard.addEventListener('drop', event => uploadFiles(event.dataTransfer.files));
  $('#paper-list').addEventListener('click', async event => {
    const button = event.target.closest('[data-remove-paper]');
    if (!button) return;
    button.disabled = true;
    try { await api(`/api/papers/${encodeURIComponent(button.dataset.removePaper)}`, { method: 'DELETE' }); await loadPapers(); toast('Paper removed from the local corpus.', 'success'); }
    catch (error) { toast(error.message, 'error'); button.disabled = false; }
  });
  $('#paper-list').addEventListener('change', event => {
    const check = event.target.closest('[data-compare-paper]');
    if (check) {
      if (check.checked) state.selectedPapers.add(check.dataset.comparePaper); else state.selectedPapers.delete(check.dataset.comparePaper);
      renderCompareTray();
    }
    const status = event.target.closest('[data-reading-paper]');
    if (status) { state.reading[status.dataset.readingPaper] = status.value; saveLocal('papertrail-reading', state.reading); toast('Reading status saved on this device.', 'success'); }
  });
  $('#library-search').addEventListener('input', () => renderPapers(state.papers));
  $('#compare-papers').addEventListener('click', () => {
    const selected = state.papers.filter(paper => state.selectedPapers.has(paper.id));
    if (selected.length < 2) return;
    const titles = selected.map(paper => `“${paper.title}”`).join(', ');
    $('#question-input').value = `Compare ${titles}. Cover the research question, method, evaluation, main findings, limitations, and cite evidence for each paper. State clearly where either paper is missing evidence.`;
    $('#question-input').focus(); $('#workspace').scrollIntoView({ behavior: 'smooth' });
  });
  $('#clear-selection').addEventListener('click', () => { state.selectedPapers.clear(); renderPapers(state.papers); });
  $('#export-notebook').addEventListener('click', () => {
    if (!state.notebook.length) { toast('Save an answer before exporting the notebook.', 'error'); return; }
    const text = `# PaperTrail Research Notebook\n\nExported ${new Date().toLocaleString()}\n${state.notebook.map((item, index) => `\n---\n\n## ${index + 1}. ${item.question}\n\n${item.answer}\n${item.note ? `\n### Research note\n${item.note}\n` : ''}${sourceMarkdown(item.sources || [])}`).join('\n')}`;
    downloadMarkdown(text, 'papertrail-research-notebook.md');
  });
  $('#notebook-list').addEventListener('click', event => {
    const remove = event.target.closest('[data-delete-note]');
    if (remove) { state.notebook = state.notebook.filter(item => item.id !== remove.dataset.deleteNote); saveLocal('papertrail-notebook', state.notebook); renderNotebook(); toast('Saved answer removed.', 'success'); return; }
    const exportButton = event.target.closest('[data-export-note]');
    if (exportButton) {
      const item = state.notebook.find(entry => entry.id === exportButton.dataset.exportNote);
      if (item) downloadMarkdown(`# ${item.question}\n\n${item.answer}${item.note ? `\n\n## Research note\n${item.note}` : ''}${sourceMarkdown(item.sources || [])}`, 'papertrail-saved-answer.md');
    }
  });
  $('#notebook-list').addEventListener('change', event => {
    const note = event.target.closest('[data-note-id]');
    if (!note) return;
    const item = state.notebook.find(entry => entry.id === note.dataset.noteId);
    if (item) { item.note = note.value; saveLocal('papertrail-notebook', state.notebook); toast('Research note saved on this device.', 'success'); }
  });
  $('#download-template').addEventListener('click', benchmarkTemplate);
  $('#eval-file').addEventListener('change', async event => {
    const file = event.target.files?.[0]; if (!file) return;
    try {
      const rows = parseCSV(await file.text());
      if (!rows.length) throw new Error('No question rows found.');
      state.evaluation = rows;
      $('#eval-selected').textContent = `${file.name} · ${rows.length} questions ready · ${rows.filter(row => row.expected_answer).length} expected answers supplied`;
      $('#run-evaluation').disabled = false;
      toast(`Loaded ${rows.length} benchmark questions.`, 'success');
    } catch (error) { toast(error.message, 'error'); }
    event.target.value = '';
  });
  $('#run-evaluation').addEventListener('click', runEvaluation);
  $('#eval-results').addEventListener('click', event => {
    const score = event.target.closest('[data-score-row]');
    if (score) {
      const row = Number(score.dataset.scoreRow);
      const target = score.dataset.target;
      const pressed = score.getAttribute('aria-pressed') === 'true';
      state.scores[row][target] = !pressed;
      score.setAttribute('aria-pressed', String(!pressed));
    }
    if (event.target.id === 'export-evaluation' && state.benchmark) {
      const blob = new Blob([JSON.stringify({ exported_at: new Date().toISOString(), ...state.benchmark, manual_scores: state.scores }, null, 2)], { type: 'application/json' });
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'papertrail-evaluation-results.json'; link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 900);
    }
  });
  const navToggle = $('#mobile-menu');
  navToggle.addEventListener('click', () => {
    const open = navToggle.getAttribute('aria-expanded') !== 'true';
    navToggle.setAttribute('aria-expanded', String(open));
    $('.main-nav').classList.toggle('open', open);
  });
  $$('.main-nav a').forEach(link => link.addEventListener('click', () => {
    $('.main-nav').classList.remove('open'); navToggle.setAttribute('aria-expanded', 'false');
  }));
}

mountPaperScene($('#paper-scene'));
setupInteractions();
renderNotebook();
checkHealth();
loadPapers();
loadRuns();
