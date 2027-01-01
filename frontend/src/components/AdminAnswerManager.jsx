import { useEffect, useState } from 'react';
import { CheckCircle2, Edit3, RefreshCw, ScrollText, Search, ShieldCheck, XCircle } from 'lucide-react';
import { api } from '../api';
import AdminAIGenerationPanel from './AdminAIGenerationPanel';

const STATUS_BADGE = {
  'Officially verified': 'badge-green',
  'Multiple-source cross-checked': 'badge-green',
  'Teacher/guide verified': 'badge-blue',
  'AI-generated suggested answer': 'badge-amber',
  'Pending verification': 'badge-blue',
  'Answer unavailable': 'badge-red',
};

export default function AdminAnswerManager() {
  const [summary, setSummary] = useState(null);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [statusFilter, setStatusFilter] = useState('all');
  const [boardFilter, setBoardFilter] = useState('');
  const [stdFilter, setStdFilter] = useState('');
  const [subjFilter, setSubjFilter] = useState('');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [reprocessing, setReprocessing] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  const [editing, setEditing] = useState(null);
  const [editForm, setEditForm] = useState({
    answer_text: '',
    explanation: '',
    marking_scheme: '',
    answer_source_url: '',
    answer_source_label: 'Admin Verified',
    verification_status: 'Officially verified',
  });

  const [showLogs, setShowLogs] = useState(false);
  const [logs, setLogs] = useState([]);
  const [discoveringGuides, setDiscoveringGuides] = useState(false);
  const [fetchingKeys, setFetchingKeys] = useState(false);
  const [keyTarget, setKeyTarget] = useState({ standard: '10th', subject: 'Tamil', medium: 'Tamil', exam_year: '2025' });
  const [valReport, setValReport] = useState(null);

  const load = async () => {
    setLoading(true);
    setErr('');
    try {
      const data = await api.getAdminAnswers({
        status: statusFilter,
        board: boardFilter,
        standard: stdFilter,
        subject: subjFilter,
        search,
        limit: 40,
      });
      setSummary(data.summary || null);
      setItems(data.items || []);
      setTotal(data.total || 0);
    } catch (e) {
      setErr(e.message || 'Failed to load answer management records.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, boardFilter, stdFilter]);

  const handleReprocess = async () => {
    setReprocessing(true);
    setMsg('');
    setErr('');
    try {
      const res = await api.reprocessAdminAnswers();
      const s = res.stats || {};
      setMsg(
        `Answer audit complete — Validated: ${s.migrated_valid || 0}, Cleared Mismatches: ${s.cleared_invalid || 0}, Grammar Solved (AI-Assisted): ${s.grammar_solved || 0}.`
      );
      await load();
    } catch (e) {
      setErr(e.message || 'Reprocess failed.');
    } finally {
      setReprocessing(false);
    }
  };

  const handleDiscoverGuides = async () => {
    setDiscoveringGuides(true);
    setMsg('');
    setErr('');
    try {
      const res = await api.discoverGuideAnswers(['10th', '11th', '12th']);
      const per = res.per_source || {};
      setMsg(
        `Discovered ${res.total_found || 0} guide/answer-key pages (${res.new_saved || 0} new) — Padasalai: ${per.Padasalai || 0}, KalviKadal: ${per.KalviKadal || 0}, Tnkalvi: ${per.Tnkalvi || 0}, SamacheerKalvi.guru: ${per['SamacheerKalvi.guru'] || 0}.`
      );
    } catch (e) {
      setErr(e.message || 'Guide discovery failed.');
    } finally {
      setDiscoveringGuides(false);
    }
  };

  const handleFetchSeparateKeys = async () => {
    setFetchingKeys(true);
    setMsg('');
    setErr('');
    try {
      const res = await api.fetchSeparateAnswerKeys(keyTarget);
      setMsg(
        `External Key Fetch (${keyTarget.standard} ${keyTarget.subject} ${keyTarget.exam_year}): found ${res.candidate_posts_found || 0} candidate posts, matched ${res.matched || 0} answers (${res.cross_checked || 0} cross-checked across 2+ sources).`
      );
      await load();
    } catch (e) {
      setErr(e.message || 'Separate answer-key fetch failed.');
    } finally {
      setFetchingKeys(false);
    }
  };

  const handleReprocessUnavailable = async () => {
    setReprocessing(true);
    setMsg('');
    setErr('');
    try {
      const res = await api.reprocessUnavailableAnswers();
      setMsg(
        `Reprocessed ${res.reprocessed_english_questions || 0} unanswered English questions — solved ${res.solved_deterministically || 0} deterministically (labeled AI-generated suggested answer).`
      );
      await load();
    } catch (e) {
      setErr(e.message || 'Unavailable answer reprocessing failed.');
    } finally {
      setReprocessing(false);
    }
  };

  const handleLoadValidation = async () => {
    try {
      const data = await api.getExtractionValidation();
      setValReport(data);
    } catch (e) {
      setErr(e.message || 'Could not load extraction validation report.');
    }
  };

  const openEdit = (item) => {
    setEditing(item);
    setEditForm({
      answer_text: item.correct_answer || '',
      explanation: item.explanation || '',
      marking_scheme: item.marking_scheme || '',
      answer_source_url: item.answer_source_url || '',
      answer_source_label: item.answer_source_label || 'Admin Verified',
      verification_status:
        item.verification_status === 'Answer unavailable' ? 'Officially verified answer' : item.verification_status,
    });
  };

  const saveEdit = async (e) => {
    e.preventDefault();
    if (!editing) return;
    setErr('');
    setMsg('');
    try {
      await api.updateAdminAnswer(editing.question_id, editForm);
      setMsg(`Saved verified answer for Question #${editing.question_id}.`);
      setEditing(null);
      await load();
    } catch (error) {
      setErr(error.message || 'Could not save answer.');
    }
  };

  const handleApprove = async (item, approve) => {
    setErr('');
    setMsg('');
    try {
      await api.approveAdminAnswer(item.question_id, approve);
      setMsg(`Question #${item.question_id} ${approve ? 'approved' : 'rejected and marked Unverified'}.`);
      await load();
    } catch (error) {
      setErr(error.message || 'Action failed.');
    }
  };

  const toggleLogs = async () => {
    const next = !showLogs;
    setShowLogs(next);
    if (next) {
      try {
        const rows = await api.getAdminAnswerLogs(40);
        setLogs(rows || []);
      } catch {
        setLogs([]);
      }
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <AdminAIGenerationPanel onGenerated={load} />
      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <ShieldCheck size={20} color="#263B35" /> Answer Keys, Verification & Mismatch Management
            </h3>
            <p className="card-subtitle">
              Inspect extracted answers, clear mismatches, approve AI-Assisted solutions, or add verified answers directly without re-uploading PDFs.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button className="btn btn-outline btn-sm" onClick={handleLoadValidation}>
              Extraction Validation
            </button>
            <button className="btn btn-outline btn-sm" onClick={handleDiscoverGuides} disabled={discoveringGuides}>
              <ShieldCheck size={14} /> {discoveringGuides ? 'Scanning Portals...' : 'Discover Guides'}
            </button>
            <button className="btn btn-outline btn-sm" onClick={handleReprocessUnavailable} disabled={reprocessing}>
              Reprocess English/Unavailable
            </button>
            <button className="btn btn-outline btn-sm" onClick={toggleLogs}>
              <ScrollText size={14} /> {showLogs ? 'Hide Logs' : 'Logs'}
            </button>
            <button className="btn btn-primary btn-sm" onClick={handleReprocess} disabled={reprocessing}>
              <RefreshCw size={14} /> {reprocessing ? 'Validating...' : 'Validate & Reprocess'}
            </button>
          </div>
        </div>

        <div style={{ marginTop: 12, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', padding: 10, borderRadius: 10, background: '#F7F5EF', border: '1px solid #E1DDD2' }}>
          <strong style={{ fontSize: '0.8rem', color: '#292B29' }}>Fetch Separate Answer Key:</strong>
          <select className="form-select" style={{ width: 90 }} value={keyTarget.standard} onChange={(e) => setKeyTarget({ ...keyTarget, standard: e.target.value })}>
            <option value="10th">10th</option><option value="11th">11th</option><option value="12th">12th</option>
          </select>
          <select className="form-select" style={{ width: 150 }} value={keyTarget.subject} onChange={(e) => setKeyTarget({ ...keyTarget, subject: e.target.value })}>
            <option value="Tamil">Tamil</option><option value="English">English</option><option value="Mathematics">Mathematics</option><option value="Science">Science</option><option value="Social Science">Social Science</option><option value="Physics">Physics</option><option value="Chemistry">Chemistry</option>
          </select>
          <select className="form-select" style={{ width: 95 }} value={keyTarget.exam_year} onChange={(e) => setKeyTarget({ ...keyTarget, exam_year: e.target.value })}>
            <option value="2026">2026</option><option value="2025">2025</option><option value="2024">2024</option>
          </select>
          <button className="btn btn-primary btn-sm" onClick={handleFetchSeparateKeys} disabled={fetchingKeys}>
            {fetchingKeys ? 'Downloading & Matching...' : 'Fetch & Match External Key'}
          </button>
        </div>

        {valReport && (
          <div style={{ marginTop: 12, maxHeight: 240, overflowY: 'auto', border: '1px solid #D5CFC2', borderRadius: 10, padding: 10, background: '#fff' }}>
            <div style={{ fontWeight: 700, fontSize: '0.84rem', marginBottom: 6 }}>
              PYQ Extraction Validation Report ({valReport.total_papers} papers)
            </div>
            <table className="data-table" style={{ fontSize: '0.78rem' }}>
              <thead>
                <tr><th>Paper</th><th>Stored</th><th>Max Q#</th><th>Missing Q#</th><th>Marks Dist</th><th>Status</th></tr>
              </thead>
              <tbody>
                {(valReport.papers || []).slice(0, 20).map((p) => (
                  <tr key={p.pdf_id}>
                    <td>{p.standard} {p.medium} {p.subject} ({p.exam_year})</td>
                    <td>{p.total_stored}</td>
                    <td>{p.max_question_number}</td>
                    <td>{p.missing_question_numbers?.length ? p.missing_question_numbers.slice(0, 8).join(', ') : 'None'}</td>
                    <td>{Object.entries(p.marks_distribution || {}).map(([k, v]) => `${k}m:${v}`).join(' ')}</td>
                    <td><span className={`badge ${p.marks_validation_status === 'ok' ? 'badge-green' : 'badge-amber'}`}>{p.marks_validation_status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {summary && (
          <div className="grid-4" style={{ marginTop: 14 }}>
            <div className="card" style={{ padding: 12, borderLeft: '4px solid #263B35' }}>
              <div style={{ fontSize: '0.76rem', color: '#68665F' }}>Officially verified answer</div>
              <div style={{ fontSize: '1.35rem', fontWeight: 800, color: '#263B35' }}>{summary.verified_official}</div>
            </div>
            <div className="card" style={{ padding: 12, borderLeft: '4px solid #263B35' }}>
              <div style={{ fontSize: '0.76rem', color: '#68665F' }}>Teacher/guide reference</div>
              <div style={{ fontSize: '1.35rem', fontWeight: 800, color: '#263B35' }}>{summary.verified_edu_source}</div>
            </div>
            <div className="card" style={{ padding: 12, borderLeft: '4px solid #7A5833' }}>
              <div style={{ fontSize: '0.76rem', color: '#68665F' }}>AI-generated suggested</div>
              <div style={{ fontSize: '1.35rem', fontWeight: 800, color: '#7A5833' }}>{summary.ai_assisted}</div>
            </div>
            <div className="card" style={{ padding: 12, borderLeft: '4px solid #b91c1c' }}>
              <div style={{ fontSize: '0.76rem', color: '#68665F' }}>Answer unavailable</div>
              <div style={{ fontSize: '1.35rem', fontWeight: 800, color: '#b91c1c' }}>{summary.missing_answers}</div>
            </div>
          </div>
        )}

        {msg && <div className="alert alert-success" style={{ marginTop: 12 }}>{msg}</div>}
        {err && <div className="alert alert-error" style={{ marginTop: 12 }}>{err}</div>}

        <div className="grid-4" style={{ marginTop: 14, alignItems: 'end' }}>
          <div className="form-group">
            <label className="form-label">Verification Filter</label>
            <select className="form-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="all">All Questions</option>
              <option value="missing">Answer unavailable</option>
              <option value="verified">Officially verified / Teacher-guide</option>
              <option value="ai_assisted">AI-generated suggested</option>
              <option value="unverified">Needs review</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">Board</label>
            <select className="form-select" value="Tamil Nadu State Board" disabled>
              <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">Class</label>
            <select className="form-select" value={stdFilter} onChange={(e) => setStdFilter(e.target.value)}>
              <option value="">All Classes</option>
              <option value="10th">10th</option>
              <option value="11th">11th</option>
              <option value="12th">12th</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">Subject / Search</label>
            <div style={{ display: 'flex', gap: 6 }}>
              <input
                className="form-input"
                placeholder="Search question or answer..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && load()}
              />
              <button className="btn btn-outline btn-sm" onClick={load} title="Search">
                <Search size={14} />
              </button>
            </div>
          </div>
        </div>
      </div>

      {editing && (
        <form className="card" onSubmit={saveEdit} style={{ border: '2px solid #263B35' }}>
          <h4 style={{ marginBottom: 8 }}>Edit Answer for Q#{editing.question_id} ({editing.board} • {editing.standard} • {editing.subject})</h4>
          <div style={{ fontSize: '0.88rem', color: '#292B29', marginBottom: 10 }}>{editing.question_text}</div>
          <div className="form-group">
            <label className="form-label">Correct / Verified Answer *</label>
            <textarea
              className="form-textarea"
              required
              rows={3}
              value={editForm.answer_text}
              onChange={(e) => setEditForm({ ...editForm, answer_text: e.target.value })}
            />
          </div>
          <div className="form-group">
            <label className="form-label">Explanation</label>
            <textarea
              className="form-textarea"
              rows={2}
              value={editForm.explanation}
              onChange={(e) => setEditForm({ ...editForm, explanation: e.target.value })}
            />
          </div>
          <div className="grid-3">
            <div className="form-group">
              <label className="form-label">Verification Status</label>
              <select
                className="form-select"
                value={editForm.verification_status}
                onChange={(e) => setEditForm({ ...editForm, verification_status: e.target.value })}
              >
                <option value="Officially verified">Officially verified</option>
                <option value="Multiple-source cross-checked">Multiple-source cross-checked</option>
                <option value="Teacher/guide verified">Teacher/guide verified</option>
                <option value="AI-generated suggested answer">AI-generated suggested answer</option>
                <option value="Pending verification">Pending verification</option>
                <option value="Answer unavailable">Answer unavailable</option>
              </select>
            </div>
            <div className="form-group">
              <label className="form-label">Source Label</label>
              <input
                className="form-input"
                value={editForm.answer_source_label}
                onChange={(e) => setEditForm({ ...editForm, answer_source_label: e.target.value })}
              />
            </div>
            <div className="form-group">
              <label className="form-label">Source URL (Optional)</label>
              <input
                className="form-input"
                value={editForm.answer_source_url}
                onChange={(e) => setEditForm({ ...editForm, answer_source_url: e.target.value })}
                placeholder="https://..."
              />
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            <button type="submit" className="btn btn-primary btn-sm">Save Verified Answer</button>
            <button type="button" className="btn btn-outline btn-sm" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      )}

      {showLogs && (
        <div className="card">
          <h4 className="card-title">Recent Answer Extraction & Repair Logs ({logs.length})</h4>
          <div className="table-wrap" style={{ marginTop: 8 }}>
            <table className="data-table">
              <thead>
                <tr><th>Q#</th><th>Strategy</th><th>Status</th><th>Conf.</th><th>Details</th></tr>
              </thead>
              <tbody>
                {logs.map((lg) => (
                  <tr key={lg.id}>
                    <td>{lg.question_id || '—'}</td>
                    <td>{lg.strategy}</td>
                    <td><span className={`badge ${lg.status === 'repaired' ? 'badge-amber' : lg.status === 'rejected' ? 'badge-red' : 'badge-green'}`}>{lg.status}</span></td>
                    <td>{Math.round((lg.confidence || 0) * 100)}%</td>
                    <td style={{ fontSize: '0.8rem' }}>{lg.details}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <h4 className="card-title">Questions ({total} matching • showing {items.length})</h4>
        {loading ? (
          <div style={{ padding: 20, color: '#68665F' }}>Loading questions...</div>
        ) : (
          <div className="table-wrap" style={{ marginTop: 10 }}>
            <table className="data-table">
              <thead>
                <tr><th>ID</th><th>Meta</th><th>Question</th><th>Answer</th><th>Status</th><th>Actions</th></tr>
              </thead>
              <tbody>
                {items.map((it) => (
                  <tr key={it.question_id}>
                    <td>#{it.question_id}</td>
                    <td style={{ fontSize: '0.78rem' }}>
                      TN {it.standard} {it.medium}<br />
                      <strong>{it.subject}</strong> • {it.question_type}
                    </td>
                    <td style={{ maxWidth: 260, fontSize: '0.82rem' }}>{it.question_text?.slice(0, 140)}</td>
                    <td style={{ maxWidth: 220, fontSize: '0.82rem', color: it.correct_answer ? '#263B35' : '#8C8980' }}>
                      {it.correct_answer ? it.correct_answer.slice(0, 120) : <em>Missing</em>}
                    </td>
                    <td>
                      <span className={`badge ${STATUS_BADGE[it.verification_status] || 'badge-red'}`}>
                        {it.verification_status}
                      </span>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <button className="btn btn-outline btn-sm" onClick={() => openEdit(it)} title="Edit answer">
                          <Edit3 size={13} /> Edit
                        </button>
                        {(it.verification_status === 'AI-generated suggested answer' || it.verification_status === 'AI-Assisted') && (
                          <>
                            <button className="btn btn-outline btn-sm" onClick={() => handleApprove(it, true)} title="Approve">
                              <CheckCircle2 size={13} color="#263B35" />
                            </button>
                            <button className="btn btn-outline btn-sm" onClick={() => handleApprove(it, false)} title="Reject">
                              <XCircle size={13} color="#b91c1c" />
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
