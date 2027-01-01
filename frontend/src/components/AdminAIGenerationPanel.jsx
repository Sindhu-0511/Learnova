import { useEffect, useState } from 'react';
import { Pause, Play, RefreshCw, Sparkles, Wifi } from 'lucide-react';
import { api } from '../api';

const SUBJECT_OPTIONS = [
  '',
  'Tamil',
  'English',
  'Mathematics',
  'Science',
  'Social Science',
  'Physics',
  'Chemistry',
  'Biology',
  'Bio-Botany',
  'Bio-Zoology',
  'Bio-Chemistry',
  'Botany',
  'Zoology',
  'Computer Science',
  'Computer Applications',
  'Business Mathematics and Statistics',
  'Commerce',
  'Accountancy',
  'Economics',
  'History',
  'Geography',
];

export default function AdminAIGenerationPanel({ onGenerated }) {
  const [status, setStatus] = useState(null);
  const [standard, setStandard] = useState('');
  const [medium, setMedium] = useState('');
  const [subject, setSubject] = useState('');
  const [chapterId, setChapterId] = useState('');
  const [connMsg, setConnMsg] = useState('');
  const [actionMsg, setActionMsg] = useState('');
  const [actionErr, setActionErr] = useState('');
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);

  const loadStatus = async () => {
    try {
      const data = await api.getAIGenerationStatus();
      setStatus(data);
    } catch {
      // ignore transient poll failures
    }
  };

  useEffect(() => {
    loadStatus();
    const id = setInterval(loadStatus, 3500);
    return () => clearInterval(id);
  }, []);

  const handleTest = async () => {
    setTesting(true);
    setConnMsg('');
    setActionErr('');
    try {
      const res = await api.testAIGenerationConnection();
      setConnMsg(res.ok ? `✅ ${res.message}` : `⚠️ ${res.message}`);
    } catch (e) {
      setActionErr(e.message || 'Connection test failed.');
    } finally {
      setTesting(false);
    }
  };

  const handleStart = async (limit, mode = 'batch') => {
    setBusy(true);
    setActionErr('');
    setActionMsg('');
    try {
      const res = await api.startAIGeneration({
        limit,
        mode,
        standard,
        medium,
        subject,
        chapter_id: chapterId ? Number(chapterId) : null,
        delay_seconds: 4.0,
      });
      if (!res.started) {
        setActionErr(res.message || 'Could not start AI batch generation.');
      } else {
        setActionMsg(res.message || 'Batch generation started.');
      }
      await loadStatus();
      if (onGenerated) onGenerated();
    } catch (e) {
      setActionErr(e.message || 'Failed to start generation.');
    } finally {
      setBusy(false);
    }
  };

  const handlePause = async () => {
    setBusy(true);
    try {
      const res = await api.pauseAIGeneration();
      setActionMsg(res.message || 'Pause requested.');
      await loadStatus();
    } catch (e) {
      setActionErr(e.message || 'Failed to pause.');
    } finally {
      setBusy(false);
    }
  };

  const handleResume = async () => {
    setBusy(true);
    setActionErr('');
    try {
      const res = await api.resumeAIGeneration();
      if (!res.started) setActionErr(res.message || 'Could not resume.');
      else setActionMsg('Resumed batch generation.');
      await loadStatus();
    } catch (e) {
      setActionErr(e.message || 'Failed to resume.');
    } finally {
      setBusy(false);
    }
  };

  const counts = status?.counts || {};
  const job = status?.job || {};
  const pct =
    job.target_limit > 0 ? Math.min(100, Math.round(((job.processed || 0) / job.target_limit) * 100)) : 0;

  return (
    <div className="card" style={{ border: '1.5px solid #c4b5fd', background: 'linear-gradient(135deg, #f5f3ff 0%, #ffffff 65%)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#4c1d95', marginBottom: 2 }}>
            <Sparkles size={20} color="#7c3aed" /> AI Answer Generation (Gemini Batch Engine)
          </h3>
          <p className="card-subtitle" style={{ marginBottom: 0 }}>
            Generates syllabus-aligned, marks-based answers for unanswered questions using <strong>{status?.model || 'gemini'}</strong>.
            Never overwrites verified official or guide answers.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-outline btn-sm" onClick={handleTest} disabled={testing}>
            <Wifi size={14} /> {testing ? 'Testing...' : 'Test Gemini Connection'}
          </button>
          <button type="button" className="btn btn-outline btn-sm" onClick={loadStatus}>
            <RefreshCw size={14} /> Refresh Counts
          </button>
        </div>
      </div>

      {/* Live real DB counters */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(135px, 1fr))', gap: 10, marginTop: 14 }}>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #e2e8f0' }}>
          <div style={{ fontSize: '0.72rem', color: '#64748b', fontWeight: 600 }}>Total Questions</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#0f172a' }}>{counts.total_questions ?? '—'}</div>
        </div>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #fecaca' }}>
          <div style={{ fontSize: '0.72rem', color: '#b91c1c', fontWeight: 600 }}>Remaining Unanswered</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#b91c1c' }}>{counts.remaining_unanswered ?? '—'}</div>
        </div>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #ddd6fe' }}>
          <div style={{ fontSize: '0.72rem', color: '#6d28d9', fontWeight: 600 }}>AI-Generated Answers</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#6d28d9' }}>{counts.ai_generated ?? '—'}</div>
        </div>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #bbf7d0' }}>
          <div style={{ fontSize: '0.72rem', color: '#047857', fontWeight: 600 }}>Verified (Official/Guide)</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#047857' }}>{counts.existing_verified ?? '—'}</div>
        </div>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #fde68a' }}>
          <div style={{ fontSize: '0.72rem', color: '#b45309', fontWeight: 600 }}>Pending Review</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#b45309' }}>{counts.pending_review ?? '—'}</div>
        </div>
        <div style={{ padding: 10, borderRadius: 10, background: '#fff', border: '1px solid #fed7aa' }}>
          <div style={{ fontSize: '0.72rem', color: '#c2410c', fontWeight: 600 }}>Generation Failures</div>
          <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#c2410c' }}>{counts.generation_failures ?? 0}</div>
        </div>
      </div>

      {/* Filters */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginTop: 14 }}>
        <select className="form-select" style={{ width: 115 }} value={standard} onChange={(e) => setStandard(e.target.value)}>
          <option value="">All Classes</option>
          <option value="10th">10th Std</option>
          <option value="11th">11th Std</option>
          <option value="12th">12th Std</option>
        </select>
        <select className="form-select" style={{ width: 120 }} value={medium} onChange={(e) => setMedium(e.target.value)}>
          <option value="">All Mediums</option>
          <option value="English">English</option>
          <option value="Tamil">Tamil</option>
        </select>
        <select className="form-select" style={{ width: 195 }} value={subject} onChange={(e) => setSubject(e.target.value)}>
          {SUBJECT_OPTIONS.map((s) => (
            <option key={s || 'all'} value={s}>{s || 'All Subjects'}</option>
          ))}
        </select>
        <input
          className="form-input"
          style={{ width: 120 }}
          type="number"
          min={1}
          placeholder="Chapter ID"
          value={chapterId}
          onChange={(e) => setChapterId(e.target.value)}
        />
      </div>

      {/* Action buttons */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy || status?.running} onClick={() => handleStart(10, 'batch')}>
          Generate 10 Answers
        </button>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy || status?.running} onClick={() => handleStart(25, 'batch')}>
          Generate 25 Answers
        </button>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy || status?.running} onClick={() => handleStart(50, 'batch')}>
          Generate 50 Answers
        </button>
        <button type="button" className="btn btn-outline btn-sm" disabled={busy || status?.running} onClick={() => handleStart(null, 'all')}>
          Generate All Eligible ({counts.eligible_unanswered ?? 0})
        </button>
        {status?.running ? (
          <button type="button" className="btn btn-outline btn-sm" disabled={busy} onClick={handlePause}>
            <Pause size={14} /> Pause
          </button>
        ) : (
          (job.pending_ids?.length > 0 || job.status === 'paused' || job.status === 'quota_paused') && (
            <button type="button" className="btn btn-outline btn-sm" disabled={busy} onClick={handleResume}>
              <Play size={14} /> Resume ({job.pending_ids?.length || 0} left)
            </button>
          )
        )}
        {(counts.generation_failures || 0) > 0 && !status?.running && (
          <button type="button" className="btn btn-outline btn-sm" disabled={busy} onClick={() => handleStart(null, 'retry_failed')}>
            <RefreshCw size={14} /> Retry Failed ({counts.generation_failures})
          </button>
        )}
      </div>

      {connMsg && (
        <div className="alert" style={{ marginTop: 10, background: '#f8fafc', border: '1px solid #cbd5e1', color: '#0f172a', fontSize: '0.84rem' }}>
          {connMsg}
        </div>
      )}
      {actionMsg && (
        <div className="alert alert-success" style={{ marginTop: 10, fontSize: '0.84rem' }}>{actionMsg}</div>
      )}
      {actionErr && (
        <div className="alert alert-error" style={{ marginTop: 10, fontSize: '0.84rem' }}>{actionErr}</div>
      )}

      {/* Real-time progress bar */}
      {job.status && job.status !== 'idle' && (
        <div style={{ marginTop: 14, padding: 12, borderRadius: 10, background: '#ffffff', border: '1px solid #e2e8f0' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.82rem', marginBottom: 6, flexWrap: 'wrap', gap: 6 }}>
            <span>
              <strong>Status:</strong>{' '}
              <span className={`badge ${job.status === 'completed' ? 'badge-green' : job.status === 'running' ? 'badge-blue' : 'badge-amber'}`}>
                {job.status}
              </span>
              {job.current_label && <span style={{ marginLeft: 8, color: '#475569' }}>{job.current_label}</span>}
            </span>
            <span style={{ fontWeight: 700, color: '#4c1d95' }}>
              {job.processed || 0} / {job.target_limit || 0} ({pct}%) • OK: {job.generated_ok || 0} • Retried: {job.retried_ok || 0} • Failed: {job.failed_count || 0}
            </span>
          </div>
          <div style={{ height: 10, borderRadius: 999, background: '#e2e8f0', overflow: 'hidden' }}>
            <div style={{ width: `${pct}%`, height: '100%', background: 'linear-gradient(90deg, #7c3aed, #2563eb)', transition: 'width 0.3s ease' }} />
          </div>
          {job.last_error && (
            <div style={{ marginTop: 6, fontSize: '0.78rem', color: '#b91c1c' }}>
              <strong>Last notice:</strong> {job.last_error}
            </div>
          )}
        </div>
      )}

      {/* Recent generated samples */}
      {Array.isArray(job.recent_generated) && job.recent_generated.length > 0 && (
        <div style={{ marginTop: 12, maxHeight: 190, overflowY: 'auto', border: '1px solid #e2e8f0', borderRadius: 10, background: '#fff', padding: 10 }}>
          <div style={{ fontWeight: 700, fontSize: '0.8rem', color: '#475569', marginBottom: 6 }}>
            Recent AI-Generated Answers (latest {job.recent_generated.length})
          </div>
          {job.recent_generated.slice(0, 6).map((item) => (
            <div key={item.question_id} style={{ fontSize: '0.78rem', padding: '5px 0', borderBottom: '1px solid #f1f5f9' }}>
              <strong>Q#{item.question_id}</strong> ({item.standard} {item.medium} {item.subject}, {item.marks}m, {item.question_type}):{' '}
              <span style={{ color: '#047857' }}>{item.answer_preview}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
