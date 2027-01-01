import { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ExternalLink,
  Eye,
  FileText,
  Globe,
  RefreshCw,
  ShieldCheck,
  Trash2,
  UploadCloud,
} from 'lucide-react';
import { api } from '../api';
import AdminAnswerManager from './AdminAnswerManager';

const PRESET_SUBJECTS = [
  'Mathematics',
  'Physics',
  'Chemistry',
  'Biology',
  'Computer Science',
  'Science',
  'Social Science',
  'English',
  'Tamil',
  'Accountancy',
  'Economics',
  'Commerce',
  'History',
  'Geography',
];

const STATUS_BADGE = {
  Completed: 'badge-green',
  PartialSuccess: 'badge-amber',
  Processing: 'badge-blue',
  Downloading: 'badge-blue',
  Discovering: 'badge-blue',
  Pending: 'badge-amber',
  NeedsReview: 'badge-amber',
  NoResults: 'badge-amber',
  SourceUnavailable: 'badge-red',
  Quarantined: 'badge-red',
  Failed: 'badge-red',
};

export default function AdminDashboard({ onDatasetChanged, initialSection = 'overview' }) {
  const [stats, setStats] = useState(null);
  const [pdfs, setPdfs] = useState([]);
  const [filterBoard, setFilterBoard] = useState('');
  const [filterStandard, setFilterStandard] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [filterCategory, setFilterCategory] = useState('');
  const [pdfSearch, setPdfSearch] = useState('');

  // Upload Form
  const [board, setBoard] = useState('Tamil Nadu State Board');
  const [standard, setStandard] = useState('10th');
  const [medium, setMedium] = useState('English');
  const now = new Date();
  const yr = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1;
  const defaultYear = `${yr}-${String(yr + 1).slice(-2)}`;
  const [academicYear, setAcademicYear] = useState(defaultYear);
  const [edition, setEdition] = useState('Standard Edition');
  const [sourceOrigin, setSourceOrigin] = useState('Admin Upload');
  const [materialCategory, setMaterialCategory] = useState('textbook');
  const [subjectChoice, setSubjectChoice] = useState('Mathematics');
  const [customSubject, setCustomSubject] = useState('');
  const [chapterNumber, setChapterNumber] = useState(1);
  const [chapterName, setChapterName] = useState('');
  const [file, setFile] = useState(null);

  const [uploading, setUploading] = useState(false);
  const [reprocessingId, setReprocessingId] = useState(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  // External Official Resource Discovery & Bulk Import
  const [extSubject, setExtSubject] = useState('Mathematics');
  const [extLoading, setExtLoading] = useState(false);
  const [extResources, setExtResources] = useState([]);
  const [extWarnings, setExtWarnings] = useState([]);
  const [importJobs, setImportJobs] = useState([]);
  const [fetchLogs, setFetchLogs] = useState([]);
  const [importing, setImporting] = useState(false);

  // Official Source Health & Multi-Agent Trace Viewer
  const [sourceHealth, setSourceHealth] = useState(null);
  const [checkingHealth, setCheckingHealth] = useState(false);
  const [traceJob, setTraceJob] = useState(null);
  const [qualityReport, setQualityReport] = useState(null);

  useEffect(() => {
    api.getQualityReport().then(setQualityReport).catch(() => {});
  }, []);
  const [traceEvents, setTraceEvents] = useState([]);
  const [loadingTrace, setLoadingTrace] = useState(false);

  // Questions Inspector & Editor Modal
  const [inspectPdf, setInspectPdf] = useState(null);
  const [pdfQuestions, setPdfQuestions] = useState([]);
  const [loadingQuestions, setLoadingQuestions] = useState(false);
  const [editingQ, setEditingQ] = useState(null);

  // Learnova Admin Extended Management (Students, Reviews, System Health)
  const [adminStudents, setAdminStudents] = useState([]);
  const [answerReviews, setAnswerReviews] = useState([]);
  const [sysHealth, setSysHealth] = useState(null);

  useEffect(() => {
    if (initialSection === 'students') {
      api.getAdminStudents().then((d) => setAdminStudents(d.students || [])).catch(() => {});
    } else if (initialSection === 'reviews') {
      api.getAdminReviews('pending').then((d) => setAnswerReviews(d.reviews || [])).catch(() => {});
    } else if (initialSection === 'health') {
      api.getAdminSystemHealth().then(setSysHealth).catch(() => {});
    }
  }, [initialSection]);

  const handleResolveReview = async (rev) => {
    const val = window.prompt(`Final marks (0 to ${rev.max_marks}):`, String(rev.proposed_marks));
    if (val === null) return;
    const notes = window.prompt('Reviewer notes (optional):', '') || '';
    try {
      await api.resolveAdminReview(rev.id, Number(val), notes);
      setMessage(`Review #${rev.id} resolved (${val}/${rev.max_marks}).`);
      const d = await api.getAdminReviews('pending');
      setAnswerReviews(d.reviews || []);
    } catch (err) {
      setError(err.message);
    }
  };

  const loadData = async () => {
    try {
      const [s, list, ext, jobs, logs] = await Promise.all([
        api.getAdminStats(),
        api.listPdfs(filterBoard, filterStandard, '', filterStatus, filterCategory),
        api.listExternalResources(filterBoard, filterStandard, '', '', filterCategory),
        api.listImportJobs(),
        api.getFetchLogs(),
      ]);
      setStats(s);
      setPdfs(list);
      setExtResources(ext);
      setImportJobs(jobs);
      setFetchLogs(logs);
    } catch (err) {
      setError(err.message);
    }
  };

  useEffect(() => {
    loadData();
  }, [filterBoard, filterStandard, filterStatus, filterCategory]);

  const handleUpload = async (e) => {
    e.preventDefault();
    const finalSubject = subjectChoice === 'Custom' ? customSubject.trim() : subjectChoice;
    if (!finalSubject || !chapterName.trim() || !file) {
      setError('Please provide board, standard, medium, subject, chapter number, chapter name, and a PDF file.');
      return;
    }

    setUploading(true);
    setError('');
    setMessage('');

    try {
      const formData = new FormData();
      formData.append('board', board);
      formData.append('standard', standard);
      formData.append('medium', medium);
      formData.append('academic_year', academicYear);
      formData.append('edition', edition.trim() || 'Standard Edition');
      formData.append('source_origin', sourceOrigin.trim() || 'Admin Upload');
      formData.append('material_category', materialCategory);
      formData.append('subject', finalSubject);
      formData.append('chapter_number', String(chapterNumber));
      formData.append('chapter_name', chapterName.trim());
      formData.append('file', file);

      const created = await api.uploadPdf(formData);
      if (created.duplicate_detected) {
        setMessage(
          `Duplicate PDF detected: "${created.filename}" is already stored for ${created.board} • ${created.standard} • ${created.subject} Ch ${created.chapter_number}. Reused existing dataset (${created.question_count} questions).`
        );
      } else {
        setMessage(
          `Uploaded "${created.filename}" (${created.board} • ${created.standard} • ${created.subject} Ch ${created.chapter_number}). Extracted ${created.question_count} question(s) and ${created.chunk_count} RAG chunk(s).${
            created.ocr_used ? ' (OCR applied for scanned pages)' : ''
          }`
        );
      }
      setChapterName('');
      setFile(null);
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
      await loadData();
    } finally {
      setUploading(false);
    }
  };

  const handleReprocess = async (pdfId) => {
    setReprocessingId(pdfId);
    setError('');
    setMessage('');
    try {
      const updated = await api.reprocessPdf(pdfId);
      setMessage(
        `Reprocessed "${updated.filename}": ${updated.status} (${updated.question_count} questions, ${updated.chunk_count} chunks).`
      );
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setReprocessingId(null);
    }
  };

  const handleDeletePdf = async (pdfId, filename) => {
    if (!window.confirm(`Delete "${filename}" and all its extracted chapters & questions?`)) {
      return;
    }
    setError('');
    setMessage('');
    try {
      await api.deletePdf(pdfId);
      setMessage(`Deleted "${filename}".`);
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleInspectQuestions = async (pdf) => {
    setInspectPdf(pdf);
    setLoadingQuestions(true);
    try {
      const qs = await api.getPdfQuestions(pdf.id);
      setPdfQuestions(qs);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingQuestions(false);
    }
  };

  const handleDeleteQuestion = async (questionId) => {
    try {
      await api.deleteQuestion(questionId);
      setPdfQuestions((prev) => prev.filter((q) => q.id !== questionId));
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleSaveEditQuestion = async (e) => {
    e.preventDefault();
    if (!editingQ) return;
    try {
      const updated = await api.updateQuestion(editingQ.id, {
        question_number: editingQ.question_number,
        question_type: editingQ.question_type,
        marks: Number(editingQ.marks),
        question_text: editingQ.question_text,
        correct_answer: editingQ.correct_answer,
        marking_scheme: editingQ.marking_scheme,
        explanation: editingQ.explanation,
        is_math: Boolean(editingQ.is_math),
      });
      setPdfQuestions((prev) => prev.map((q) => (q.id === updated.id ? updated : q)));
      setEditingQ(null);
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDiscoverExternal = async () => {
    setExtLoading(true);
    setError('');
    setExtWarnings([]);
    try {
      const res = await api.discoverResources({
        board,
        standard,
        medium,
        academic_year: academicYear,
        subject: extSubject.trim() || 'Mathematics',
      });
      setExtResources(res.resources || []);
      setExtWarnings(res.warnings || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setExtLoading(false);
    }
  };

  const handleApproveResource = async (resourceId) => {
    try {
      const updated = await api.approveResource(resourceId);
      setExtResources((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
    } catch (err) {
      setError(err.message);
    }
  };

  const handleRefreshBackground = async () => {
    setError('');
    setMessage('');
    try {
      const res = await api.refreshResources();
      setMessage(res.message || 'Background resource discovery started.');
      setTimeout(() => loadData(), 2500);
    } catch (err) {
      setError(err.message);
    }
  };

  const handleCheckSourceHealth = async () => {
    setCheckingHealth(true);
    setError('');
    try {
      const res = await api.getAdminSourceHealth();
      setSourceHealth(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setCheckingHealth(false);
    }
  };

  const handleViewTrace = async (job) => {
    setTraceJob(job);
    setLoadingTrace(true);
    setTraceEvents([]);
    try {
      const res = await api.getResourceJobTrace(job.id);
      setTraceEvents(res.events || []);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingTrace(false);
    }
  };

  const handleRetryJob = async (jobId) => {
    setImporting(true);
    setError('');
    try {
      const job = await api.retryImportJob(jobId);
      setMessage(
        `Retried Job #${jobId} -> New Job #${job.id} (${job.status}): Imported ${job.imported_count}, Skipped ${job.skipped_count}.`
      );
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setImporting(false);
    }
  };

  const handleBulkImport = async (targetBoard, targetStandard, targetSubject, category = 'textbook') => {
    setImporting(true);
    setError('');
    setMessage('');
    try {
      const job = await api.importOfficialResources({
        board: targetBoard,
        standard: targetStandard,
        medium,
        subject: targetSubject,
        category,
        academic_year: academicYear,
        max_files: 20,
      });
      setMessage(
        `Import Job #${job.id} (${job.status}): Found ${job.total_found} PDF(s), Imported ${job.imported_count}, Skipped ${job.skipped_count} duplicate(s).${
          job.error_message ? ` Notes: ${job.error_message}` : ''
        }`
      );
      await loadData();
      onDatasetChanged?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 22 }}>
      <div className="ln-admin-hero">
        <div>
          <div style={{ fontSize: '0.72rem', fontWeight: 800, textTransform: 'uppercase', letterSpacing: '0.08em', color: '#D4B999' }}>
            Learnova AI • Admin Analytics Console
          </div>
          <h2 style={{ fontSize: '1.46rem', fontWeight: 900, marginTop: 4 }}>
            Content Pipeline, Verification &amp; Coverage Control
          </h2>
          <p style={{ fontSize: '0.86rem', color: '#D5CFC2', marginTop: 3 }}>
            Real-time database telemetry, SCERT/DGE resource imports, quality checks, and AI answer generation.
          </p>
        </div>
        {qualityReport && (
          <div style={{ background: 'rgba(255,255,255,0.12)', border: '1px solid rgba(255,255,255,0.22)', borderRadius: 14, padding: '10px 16px', fontSize: '0.8rem' }}>
            <div>Total Stored Qs: <strong>{qualityReport.total_questions?.toLocaleString() || 0}</strong></div>
            <div style={{ color: '#DECBB0' }}>Needs Review: <strong>{qualityReport.encoding_needs_review || 0}</strong></div>
          </div>
        )}
      </div>
      {initialSection === 'students' && (
        <div className="card">
          <h3 className="card-title">Student Management ({adminStudents.length})</h3>
          <p className="card-subtitle">Registered student profiles (passwords excluded).</p>
          <div style={{ overflowX: 'auto', marginTop: 12 }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th><th>Email</th><th>Board</th><th>Std</th><th>Medium</th><th>Group</th><th>Tests</th><th>Avg %</th>
                </tr>
              </thead>
              <tbody>
                {adminStudents.map((s) => (
                  <tr key={s.id}>
                    <td><strong>{s.name}</strong></td>
                    <td>{s.email || '—'}</td>
                    <td>{s.board}</td>
                    <td>{s.standard}</td>
                    <td>{s.medium}</td>
                    <td>{s.academic_group || '—'}</td>
                    <td>{s.mock_tests_count}</td>
                    <td>{s.average_percentage}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {initialSection === 'answers' && <AdminAnswerManager />}

      {initialSection === 'reviews' && (
        <div className="card">
          <h3 className="card-title">Pending Evaluation Reviews ({answerReviews.length})</h3>
          <p className="card-subtitle">Handwritten or ambiguous descriptive answers flagged for admin review.</p>
          {answerReviews.length === 0 ? (
            <div style={{ padding: 20, color: '#68665F' }}>No answers currently awaiting manual review.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 12 }}>
              {answerReviews.map((rev) => (
                <div key={rev.id} style={{ border: '1px solid #E1DDD2', borderRadius: 12, padding: 14 }}>
                  <div style={{ fontWeight: 700 }}>{rev.subject} • {rev.student_name} • Max {rev.max_marks} mark(s)</div>
                  <div style={{ fontSize: '0.86rem', color: '#292B29', marginTop: 4 }}>{rev.question_text}</div>
                  <div style={{ fontSize: '0.82rem', color: '#68665F', marginTop: 6 }}>
                    <strong>Answer:</strong> {rev.student_answer || rev.extracted_handwriting_text || '(handwritten image)'}
                  </div>
                  <div style={{ fontSize: '0.8rem', color: '#7A5833', marginTop: 4 }}>{rev.reason} (Proposed: {rev.proposed_marks})</div>
                  <button className="btn btn-primary btn-sm" style={{ marginTop: 8 }} onClick={() => handleResolveReview(rev)}>
                    Approve / Override Marks
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {initialSection === 'health' && sysHealth && (
        <div className="card">
          <h3 className="card-title">Learnova AI System Health</h3>
          <div className="grid-4" style={{ marginTop: 12 }}>
            <div className="card"><strong>Database</strong><div>{sysHealth.database_integrity}</div></div>
            <div className="card"><strong>Disk Free</strong><div>{sysHealth.disk_free_gb} / {sysHealth.disk_total_gb} GB</div></div>
            <div className="card"><strong>Mediums</strong><div>{(sysHealth.allowed_mediums || []).join(', ')}</div></div>
            <div className="card"><strong>OCR Binary</strong><div>{sysHealth.tesseract_configured ? 'Configured' : 'Unavailable'}</div></div>
          </div>
        </div>
      )}

      {/* Admin KPI & Automatic Import Status Dashboard */}
      {stats && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="grid-4 ln-3d-stage">
            <div className="ln-kpi-3d" style={{ background: 'linear-gradient(145deg, #1B2A26 0%, #263B35 100%)' }}>
              <div style={{ fontSize: '0.78rem', color: '#D4C8B4', fontWeight: 600 }}>Resources Discovered</div>
              <div style={{ fontSize: '1.75rem', fontWeight: 800, marginTop: 4, color: '#F7F5EF' }}>
                {stats.resources_discovered || 0}
              </div>
              <div style={{ fontSize: '0.73rem', color: '#E2DCD0', marginTop: 4 }}>
                Official: {stats.official_resources || 0} • Secondary: {stats.secondary_resources || 0}
              </div>
            </div>
            <div className="ln-kpi-3d" style={{ background: 'linear-gradient(145deg, #263B35 0%, #526B50 100%)' }}>
              <div style={{ fontSize: '0.78rem', color: '#DCE3EA', fontWeight: 600 }}>PDFs Processed / Review</div>
              <div style={{ fontSize: '1.75rem', fontWeight: 800, marginTop: 4, color: '#F7F5EF' }}>
                {stats.completed_pdfs} <span style={{ fontSize: '0.92rem', color: '#E2C59B' }}>/ {stats.review_pdfs || 0}</span>
              </div>
              <div style={{ fontSize: '0.73rem', color: '#DCE3EA', marginTop: 4 }}>
                Quarantined: {stats.quarantined_pdfs || 0} • Waiting: {stats.waiting_pdfs || 0}
              </div>
            </div>
            <div className="ln-kpi-3d" style={{ background: 'linear-gradient(145deg, #7A5833 0%, #A77B50 100%)' }}>
              <div style={{ fontSize: '0.78rem', color: '#F5EDE1', fontWeight: 600 }}>Questions &amp; PYQs</div>
              <div style={{ fontSize: '1.75rem', fontWeight: 800, marginTop: 4, color: '#F7F5EF' }}>
                {stats.total_questions} <span style={{ fontSize: '0.9rem', opacity: 0.92 }}>({stats.total_chapters} ch)</span>
              </div>
              <div style={{ fontSize: '0.73rem', color: '#F5EDE1', marginTop: 4 }}>
                PYQs: {stats.total_pyqs || 0} • Sample Papers: {stats.total_sample_questions || 0}
              </div>
            </div>
            <div
              className="ln-kpi-3d"
              style={{
                background:
                  (stats.failed_downloads || 0) + (stats.failed_pdfs || 0) > 0
                    ? 'linear-gradient(145deg, #7A4231 0%, #A65D45 100%)'
                    : 'linear-gradient(145deg, #292B29 0%, #424642 100%)',
              }}
            >
              <div style={{ fontSize: '0.78rem', color: '#F3E5DE', fontWeight: 600 }}>Failed Downloads / Processing</div>
              <div style={{ fontSize: '1.75rem', fontWeight: 800, marginTop: 4, color: '#F7F5EF' }}>
                {stats.failed_downloads || 0} / {stats.failed_pdfs || 0}
              </div>
              <div style={{ fontSize: '0.73rem', color: '#F3E5DE', marginTop: 4 }}>
                Last update: {stats.last_fetch_at ? new Date(stats.last_fetch_at).toLocaleString() : 'Never'}
              </div>
            </div>
          </div>

          {/* Real Answer Coverage Visual Bar Chart */}
          {qualityReport?.answer_status_counts && qualityReport.total_questions > 0 && (() => {
            const counts = qualityReport.answer_status_counts;
            const tot = Math.max(1, qualityReport.total_questions);
            const off = (counts['Officially verified'] || 0) + (counts['Textbook verified'] || 0);
            const guide = counts['Teacher/guide verified'] || 0;
            const ai = counts['AI-generated suggested answer'] || 0;
            const unavail = counts['Answer unavailable'] || 0;
            const pct = (n) => ((n / tot) * 100).toFixed(1);
            return (
              <div className="ln-glass-card">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 10 }}>
                  <div style={{ fontWeight: 700, color: '#263B35', fontSize: '0.96rem' }}>
                    Live Question &amp; Answer Coverage Chart
                  </div>
                  <div style={{ fontSize: '0.8rem', color: '#5A5C56' }}>
                    Covered: <strong>{(((off + guide + ai) / tot) * 100).toFixed(1)}%</strong> ({(off + guide + ai).toLocaleString()} / {tot.toLocaleString()})
                  </div>
                </div>
                <div className="ln-coverage-bar" role="img" aria-label="Answer coverage breakdown">
                  <div style={{ width: `${pct(off)}%`, background: '#263B35' }} title={`Official & Textbook verified: ${off}`} />
                  <div style={{ width: `${pct(guide)}%`, background: '#A77B50' }} title={`Teacher/guide verified: ${guide}`} />
                  <div style={{ width: `${pct(ai)}%`, background: '#A65D45' }} title={`AI-generated suggested: ${ai}`} />
                  <div style={{ width: `${pct(unavail)}%`, background: '#E8E3D8' }} title={`Answer unavailable: ${unavail}`} />
                </div>
                <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginTop: 10, fontSize: '0.78rem', color: '#292B29' }}>
                  <span><span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: '#263B35', marginRight: 5 }} />Official/Textbook: <strong>{off.toLocaleString()}</strong> ({pct(off)}%)</span>
                  <span><span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: '#A77B50', marginRight: 5 }} />Guide: <strong>{guide.toLocaleString()}</strong> ({pct(guide)}%)</span>
                  <span><span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: '#A65D45', marginRight: 5 }} />AI-Suggested: <strong>{ai.toLocaleString()}</strong> ({pct(ai)}%)</span>
                  <span><span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 2, background: '#E8E3D8', border: '1px solid #CFC7B4', marginRight: 5 }} />Unavailable: <strong>{unavail.toLocaleString()}</strong> ({pct(unavail)}%)</span>
                </div>
              </div>
            );
          })()}
        </div>
      )}

      {message && <div className="alert alert-success">{message}</div>}
      {error && <div className="alert alert-error">{error}</div>}

      {/* Upload Textbook PDF */}
      <div className="card">
        <h2 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <ShieldCheck size={20} color="#263B35" /> Admin Dashboard – Textbook PDF Upload
        </h2>
        <p className="card-subtitle">
          Upload chapter-wise Samacheer Kalvi textbook PDFs or DGE public exam papers for Tamil Nadu State Board (10th–12th). Scanned PDFs
          are automatically processed with Gemini Vision OCR / Tesseract when needed.
        </p>

        <form onSubmit={handleUpload} className="form-grid">
          <div className="form-group">
            <label className="form-label">Board *</label>
            <select className="select" value="Tamil Nadu State Board" disabled>
              <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Standard *</label>
            <select className="select" value={standard} onChange={(e) => setStandard(e.target.value)}>
              <option value="10th">10th Standard</option>
              <option value="11th">11th Standard</option>
              <option value="12th">12th Standard</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Medium *</label>
            <select className="select" value={medium} onChange={(e) => setMedium(e.target.value)}>
              <option value="English">English</option>
              <option value="Tamil">Tamil</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Academic Year *</label>
            <input
              className="input"
              value={academicYear}
              onChange={(e) => setAcademicYear(e.target.value)}
              placeholder="e.g. 2025-26"
              required
            />
          </div>

          <div className="form-group">
            <label className="form-label">Textbook Edition</label>
            <input
              className="input"
              value={edition}
              onChange={(e) => setEdition(e.target.value)}
              placeholder="e.g. 2025 Samacheer Revised"
            />
          </div>

          <div className="form-group">
            <label className="form-label">Source Origin</label>
            <input
              className="input"
              value={sourceOrigin}
              onChange={(e) => setSourceOrigin(e.target.value)}
              placeholder="e.g. TN SCERT / TN DGE Official"
            />
          </div>

          <div className="form-group">
            <label className="form-label">Material Category *</label>
            <select
              className="select"
              value={materialCategory}
              onChange={(e) => setMaterialCategory(e.target.value)}
            >
              <option value="textbook">Textbook</option>
              <option value="syllabus">Syllabus</option>
              <option value="previous_year">Previous-Year Paper (PYQ)</option>
              <option value="sample_paper">Sample Paper (SQP)</option>
              <option value="question_bank">Question Bank</option>
              <option value="answer_key">Answer Key</option>
              <option value="marking_scheme">Marking Scheme</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Subject *</label>
            <select
              className="select"
              value={subjectChoice}
              onChange={(e) => setSubjectChoice(e.target.value)}
            >
              {PRESET_SUBJECTS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
              <option value="Custom">+ Other / Custom Subject</option>
            </select>
          </div>

          {subjectChoice === 'Custom' && (
            <div className="form-group">
              <label className="form-label">Custom Subject Name *</label>
              <input
                className="input"
                placeholder="e.g. Economics"
                value={customSubject}
                onChange={(e) => setCustomSubject(e.target.value)}
                required
              />
            </div>
          )}

          <div className="form-group">
            <label className="form-label">Chapter Number *</label>
            <input
              type="number"
              className="input"
              min={1}
              value={chapterNumber}
              onChange={(e) => setChapterNumber(e.target.value)}
              required
            />
          </div>

          <div className="form-group">
            <label className="form-label">Chapter Name *</label>
            <input
              className="input"
              placeholder="e.g. Quadratic Equations"
              value={chapterName}
              onChange={(e) => setChapterName(e.target.value)}
              required
            />
          </div>

          <div className="form-group">
            <label className="form-label">Textbook PDF File *</label>
            <input
              type="file"
              accept=".pdf,application/pdf"
              className="input"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
              required
            />
          </div>

          <div className="form-group" style={{ justifyContent: 'flex-end' }}>
            <button type="submit" className="btn btn-primary" disabled={uploading}>
              <UploadCloud size={16} />
              {uploading ? 'Extracting & Indexing...' : 'Upload & Process PDF'}
            </button>
          </div>
        </form>
      </div>

      {/* Manage Uploaded PDFs */}
      <div className="card">
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 12,
            marginBottom: 16,
          }}
        >
          <div>
            <h3 className="card-title" style={{ marginBottom: 2 }}>Uploaded Textbook PDFs</h3>
            <p style={{ fontSize: '0.86rem', color: '#68665F' }}>
              View extracted questions, reprocess scanned PDFs, or delete datasets.
            </p>
          </div>

          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <input
              className="input"
              style={{ width: 210 }}
              placeholder="Search subject, chapter, file..."
              value={pdfSearch}
              onChange={(e) => setPdfSearch(e.target.value)}
            />
            <select
              className="select"
              style={{ width: 190 }}
              value="Tamil Nadu State Board"
              disabled
            >
              <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
            </select>

            <select
              className="select"
              style={{ width: 170 }}
              value={filterStandard}
              onChange={(e) => setFilterStandard(e.target.value)}
            >
              <option value="">All Standards</option>
              <option value="10th">10th Standard</option>
              <option value="11th">11th Standard</option>
              <option value="12th">12th Standard</option>
            </select>

            <select
              className="select"
              style={{ width: 170 }}
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
            >
              <option value="">All Statuses</option>
              <option value="Completed">Completed</option>
              <option value="NeedsReview">Needs Review</option>
              <option value="Quarantined">Quarantined</option>
              <option value="Failed">Failed</option>
            </select>

            <select
              className="select"
              style={{ width: 180 }}
              value={filterCategory}
              onChange={(e) => setFilterCategory(e.target.value)}
            >
              <option value="">All Categories</option>
              <option value="textbook">Textbook</option>
              <option value="syllabus">Syllabus</option>
              <option value="previous_year">Previous-Year (PYQ)</option>
              <option value="sample_paper">Sample Paper (SQP)</option>
              <option value="question_bank">Question Bank</option>
            </select>
          </div>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Board</th>
                <th>Std</th>
                <th>Subject</th>
                <th>Chapter</th>
                <th>PDF Filename</th>
                <th>Pages</th>
                <th>Questions</th>
                <th>Status</th>
                <th>Upload Date</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {pdfs.length === 0 && (
                <tr>
                  <td colSpan={10} style={{ textAlign: 'center', color: '#68665F', padding: 24 }}>
                    No textbook PDFs uploaded yet. Upload your first chapter PDF above.
                  </td>
                </tr>
              )}
              {pdfs
                .filter((p) => {
                  const term = pdfSearch.trim().toLowerCase();
                  if (!term) return true;
                  return `${p.subject} ${p.chapter_name} ${p.filename}`.toLowerCase().includes(term);
                })
                .map((p) => (
                <tr key={p.id}>
                  <td>
                    <span className="badge badge-blue">{p.board}</span>
                  </td>
                  <td>{p.standard}</td>
                  <td style={{ fontWeight: 600 }}>{p.subject}</td>
                  <td>
                    Ch {p.chapter_number}: {p.chapter_name}
                  </td>
                  <td>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <FileText size={14} color="#263B35" />
                      {p.filename}
                    </span>
                  </td>
                  <td>{p.total_pages}</td>
                  <td>
                    <span className="badge badge-green">{p.question_count} Total</span>
                    <div style={{ fontSize: '0.74rem', color: '#68665F', marginTop: 4 }}>
                      MCQ: {p.mcq_count} • Desc: {p.descriptive_count} • Math: {p.math_count}
                    </div>
                  </td>
                  <td>
                    <span className={`badge ${STATUS_BADGE[p.status] || 'badge-blue'}`}>
                      {p.status}
                    </span>
                    <div style={{ fontSize: '0.7rem', color: '#68665F', marginTop: 2 }}>
                      {p.material_category} • {p.validation_status}
                    </div>
                    {(p.processing_error || p.review_reason) && (
                      <div style={{ fontSize: '0.74rem', color: '#b91c1c', marginTop: 4 }}>
                        {p.processing_error || p.review_reason}
                      </div>
                    )}
                  </td>
                  <td style={{ fontSize: '0.8rem', color: '#68665F' }}>
                    {new Date(p.uploaded_at).toLocaleDateString()}
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button
                        className="btn btn-outline btn-sm"
                        onClick={() => handleInspectQuestions(p)}
                        title="View extracted questions"
                      >
                        <Eye size={14} />
                      </button>
                      <button
                        className="btn btn-outline btn-sm"
                        disabled={reprocessingId === p.id}
                        onClick={() => handleReprocess(p.id)}
                        title="Reprocess PDF"
                      >
                        <RefreshCw size={14} />
                      </button>
                      <button
                        className="btn btn-danger btn-sm"
                        onClick={() => handleDeletePdf(p.id, p.filename)}
                        title="Delete PDF"
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Content Quality Report Strip (Hackathon Verification Panel) */}
      {qualityReport && (
        <div className="card" style={{ borderLeft: '4px solid #263B35', background: 'linear-gradient(120deg, #EEEAE0 0%, #ffffff 70%)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div>
              <h3 className="card-title" style={{ marginBottom: 2, color: '#263B35' }}>
                Content &amp; Answer Quality Report (Live SQLite Audit)
              </h3>
              <p style={{ fontSize: '0.82rem', color: '#68665F', margin: 0 }}>
                Tracks real encoding health, duplicate groups, missing answers, merged headers, and medium purity across TN State Board datasets.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => api.getQualityReport().then(setQualityReport).catch(() => {})}
            >
              <RefreshCw size={14} /> Refresh Audit
            </button>
          </div>
          <div className="grid-4" style={{ marginTop: 12 }}>
            <div style={{ background: '#fff', border: '1px solid #E7EFEA', borderRadius: 10, padding: '10px 12px' }}>
              <div style={{ fontSize: '0.72rem', color: '#68665F' }}>Active Questions</div>
              <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#292B29' }}>{qualityReport.total_questions ?? '—'}</div>
            </div>
            <div style={{ background: '#fff', border: '1px solid #DECBB0', borderRadius: 10, padding: '10px 12px' }}>
              <div style={{ fontSize: '0.72rem', color: '#68665F' }}>Needs Review (Encoding)</div>
              <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#7A5833' }}>{qualityReport.encoding_needs_review ?? 0}</div>
            </div>
            <div style={{ background: '#fff', border: '1px solid #fecaca', borderRadius: 10, padding: '10px 12px' }}>
              <div style={{ fontSize: '0.72rem', color: '#68665F' }}>Answer Unavailable</div>
              <div style={{ fontSize: '1.25rem', fontWeight: 800, color: '#b91c1c' }}>{qualityReport.answer_status_counts?.['Answer unavailable'] ?? '—'}</div>
            </div>
            <div style={{ background: '#fff', border: '1px solid #BAC9C1', borderRadius: 10, padding: '10px 12px' }}>
              <div style={{ fontSize: '0.72rem', color: '#68665F' }}>Official / Guide / AI</div>
              <div style={{ fontSize: '0.95rem', fontWeight: 800, color: '#263B35', marginTop: 3 }}>
                {qualityReport.answer_status_counts?.['Officially verified'] ?? 0} /{' '}
                {(qualityReport.answer_status_counts?.['Teacher/guide verified'] ?? 0) + (qualityReport.answer_status_counts?.['Multiple-source cross-checked'] ?? 0)} /{' '}
                {qualityReport.answer_status_counts?.['AI-generated suggested answer'] ?? 0}
              </div>
            </div>
          </div>
          <div style={{ fontSize: '0.78rem', color: '#68665F', marginTop: 8, display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            <span>Duplicate groups: <strong>{qualityReport.duplicate_groups ?? 0}</strong></span>
            <span>Incomplete/half-cut: <strong>{qualityReport.incomplete_questions ?? 0}</strong></span>
            <span>Merged headers: <strong>{qualityReport.merged_header_questions ?? 0}</strong></span>
            <span>Mixed Tamil in English-med: <strong>{qualityReport.tamil_mixed_in_english_count ?? 0}</strong></span>
          </div>
        </div>
      )}

      {/* Official Source Health Strip */}
      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 2 }}>
              <Globe size={18} color="#263B35" /> Official Source Health (Strict TLS + GET Probes)
            </h3>
            <p style={{ fontSize: '0.84rem', color: '#68665F', margin: 0 }}>
              Live DNS, TLS, and HTTP reachability across TN SCERT, TN DGE, and Samacheer guide portals.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={handleCheckSourceHealth}
            disabled={checkingHealth}
          >
            <RefreshCw size={14} /> {checkingHealth ? 'Checking...' : 'Check Official Sources'}
          </button>
        </div>

        {sourceHealth && (
          <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ fontSize: '0.8rem', color: '#68665F' }}>
              Healthy: <strong>{sourceHealth.healthy}</strong> / {sourceHealth.total} • Degraded: <strong>{sourceHealth.degraded}</strong> • Checked: {new Date(sourceHealth.checked_at).toLocaleTimeString()}
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {(sourceHealth.sources || []).map((src) => (
                <div
                  key={src.url}
                  style={{
                    padding: '6px 10px',
                    borderRadius: 8,
                    border: `1px solid ${src.status === 'ok' ? '#bbf7d0' : '#fecaca'}`,
                    background: src.status === 'ok' ? '#f0fdf4' : '#fef2f2',
                    fontSize: '0.78rem',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 2,
                    minWidth: 185,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <strong>{src.label}</strong>
                    <span className={`badge ${src.status === 'ok' ? 'badge-green' : 'badge-red'}`}>
                      {src.status}
                    </span>
                  </div>
                  <div style={{ color: '#68665F' }}>{src.domain}</div>
                  <div style={{ color: '#68665F' }}>
                    {src.http_status ? `HTTP ${src.http_status}` : src.error_kind} • {src.latency_ms}ms
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* External Official Syllabus & Textbook Discovery */}
      <div className="card">
        <h3 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Globe size={19} color="#263B35" /> Official TN SCERT &amp; DGE Resource Discovery
        </h3>
        <p className="card-subtitle">
          Discover official resources from <code>textbookcorp.tn.gov.in</code>, <code>tnschools.gov.in</code>,
          and <code>dge.tn.gov.in</code> (plus optional teacher/guide key links from Padasalai, KalviKadal &amp; SamacheerKalvi.guru).
        </p>

        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'flex-end', marginBottom: 14 }}>
          <div className="form-group" style={{ minWidth: 200 }}>
            <label className="form-label">Subject to Search / Import</label>
            <input
              className="input"
              value={extSubject}
              onChange={(e) => setExtSubject(e.target.value)}
              placeholder="e.g. Mathematics"
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleDiscoverExternal}
            disabled={extLoading}
          >
            <Globe size={16} />
            {extLoading ? 'Searching Official Portals...' : `Search ${board} (${standard}, ${academicYear})`}
          </button>
        </div>

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport('ALL', 'ALL', 'ALL', 'all')}
          >
            <UploadCloud size={14} /> {importing ? 'Importing...' : 'Import All Resources'}
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport('ALL', 'ALL', 'ALL', 'syllabus')}
          >
            Fetch All Syllabus
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport('ALL', 'ALL', 'ALL', 'previous_year')}
          >
            Fetch All Previous-Year Papers
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport(board, standard, extSubject.trim() || 'ALL', 'textbook')}
          >
            Fetch Textbooks
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport(board, standard, extSubject.trim() || 'ALL', 'sample_paper')}
          >
            Fetch Sample Papers
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={importing}
            onClick={() => handleBulkImport(board, standard, extSubject.trim() || 'ALL', 'all')}
          >
            Import {board} {standard} {extSubject || 'All'}
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={handleRefreshBackground}
          >
            <RefreshCw size={13} /> Update Resources
          </button>
        </div>

        {fetchLogs.length > 0 && (
          <div style={{ marginBottom: 14 }}>
            <div className="form-label" style={{ marginBottom: 6 }}>Scheduled Resource Fetch Logs</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {fetchLogs.slice(0, 4).map((lg) => (
                <div
                  key={lg.id}
                  style={{
                    padding: '7px 12px',
                    borderRadius: 8,
                    border: '1px solid #E1DDD2',
                    background: '#F7F5EF',
                    fontSize: '0.82rem',
                    display: 'flex',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <span>
                    <strong>[{lg.trigger_type}]</strong> {lg.board} — Found {lg.resources_found} new link(s)
                    {lg.details ? ` • ${lg.details.slice(0, 90)}` : ''}
                  </span>
                  <span className={`badge ${lg.status === 'Success' ? 'badge-green' : lg.status === 'Partial' ? 'badge-amber' : 'badge-red'}`}>
                    {lg.status}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {importJobs.length > 0 && (
          <div style={{ marginBottom: 14 }}>
            <div className="form-label" style={{ marginBottom: 6 }}>Recent Official Import Jobs</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {importJobs.slice(0, 5).map((j) => (
                <div
                  key={j.id}
                  style={{
                    padding: '8px 12px',
                    borderRadius: 8,
                    border: '1px solid #E1DDD2',
                    background: '#F7F5EF',
                    fontSize: '0.84rem',
                    display: 'flex',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <span>
                    <strong>{j.board}</strong> • {j.standard} • {j.subject} ({j.category}) — Found {j.total_found}, Imported {j.imported_count}, Skipped {j.skipped_count}
                  </span>
                  <span style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span className={`badge ${STATUS_BADGE[j.status] || 'badge-blue'}`}>{j.status}</span>
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => handleViewTrace(j)}
                      title="View Multi-Agent Execution Trace"
                    >
                      Trace
                    </button>
                    {(j.status === 'Failed' || j.status === 'SourceUnavailable') && (
                      <button
                        type="button"
                        className="btn btn-outline btn-sm"
                        disabled={importing}
                        onClick={() => handleRetryJob(j.id)}
                      >
                        Retry
                      </button>
                    )}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {extWarnings.length > 0 && (
          <div className="alert alert-info" style={{ fontSize: '0.84rem' }}>
            {extWarnings.join(' | ')}
          </div>
        )}

        {extResources.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Board & Std</th>
                  <th>Year</th>
                  <th>Source Domain</th>
                  <th>Original URL</th>
                  <th>Approval</th>
                </tr>
              </thead>
              <tbody>
                {extResources.map((r) => (
                  <tr key={r.id}>
                    <td style={{ fontWeight: 600 }}>{r.title}</td>
                    <td>
                      {r.board} • {r.standard}
                    </td>
                    <td>{r.academic_year}</td>
                    <td>
                      <div>{r.source_domain}</div>
                      <div style={{ fontSize: '0.7rem', color: '#68665F' }}>
                        {r.material_category} • {r.source_classification} • {r.validation_status}
                      </div>
                    </td>
                    <td>
                      <a
                        href={r.source_url}
                        target="_blank"
                        rel="noreferrer"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: '#263B35' }}
                      >
                        Open <ExternalLink size={13} />
                      </a>
                    </td>
                    <td>
                      {r.approved_by_admin ? (
                        <span className="badge badge-green">
                          <CheckCircle2 size={13} /> Approved
                        </span>
                      ) : (
                        <button
                          className="btn btn-outline btn-sm"
                          onClick={() => handleApproveResource(r.id)}
                        >
                          Approve Resource
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Multi-Agent Execution Trace Modal */}
      {traceJob && (
        <div className="modal-backdrop">
          <div className="modal-card wide">
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
              <div>
                <h3 style={{ fontSize: '1.12rem', fontWeight: 700, color: '#1B2A26' }}>
                  Agent Trace — Job #{traceJob.id} ({traceJob.board} • {traceJob.standard} • {traceJob.subject})
                </h3>
                <div style={{ fontSize: '0.82rem', color: '#68665F' }}>
                  Status: {traceJob.status} • {traceEvents.length} trace event(s)
                </div>
              </div>
              <button className="btn btn-outline btn-sm" onClick={() => setTraceJob(null)}>
                Close
              </button>
            </div>
            {loadingTrace ? (
              <p>Loading agent trace...</p>
            ) : traceEvents.length === 0 ? (
              <div className="alert alert-info">
                No agent trace events were recorded for this job (it may have run before the multi-agent upgrade).
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {traceEvents.map((ev) => (
                  <div
                    key={ev.id}
                    style={{
                      padding: '10px 12px',
                      border: '1px solid #E1DDD2',
                      borderRadius: 8,
                      background: '#F7F5EF',
                      fontSize: '0.83rem',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
                      <strong>{ev.agent_name}</strong>
                      <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                        {ev.source_domain && <span className="badge badge-blue">{ev.source_domain}</span>}
                        {ev.error_kind && <span className="badge badge-amber">{ev.error_kind}</span>}
                        <span className={`badge ${ev.status === 'ok' ? 'badge-green' : ev.status === 'warning' ? 'badge-amber' : 'badge-red'}`}>
                          {ev.status} • {ev.duration_ms}ms
                        </span>
                      </div>
                    </div>
                    <div style={{ color: '#292B29' }}>{ev.message}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Inspect Questions Modal */}
      {inspectPdf && (
        <div className="modal-backdrop">
          <div className="modal-card wide">
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                marginBottom: 14,
              }}
            >
              <div>
                <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: '#1B2A26' }}>
                  {inspectPdf.board} • {inspectPdf.standard} {inspectPdf.subject} — Ch{' '}
                  {inspectPdf.chapter_number}: {inspectPdf.chapter_name}
                </h3>
                <div style={{ fontSize: '0.84rem', color: '#68665F' }}>
                  Extracted & stored questions ({pdfQuestions.length})
                </div>
              </div>
              <button className="btn btn-outline btn-sm" onClick={() => setInspectPdf(null)}>
                Close
              </button>
            </div>

            {loadingQuestions ? (
              <p>Loading questions...</p>
            ) : pdfQuestions.length === 0 ? (
              <div className="alert alert-info">
                No structured Q&A pairs were auto-detected in this PDF. RAG text chunks are indexed
                for AI-grounded question generation.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                {pdfQuestions.map((q, idx) => (
                  <div
                    key={q.id}
                    style={{
                      padding: 14,
                      border: '1px solid #E1DDD2',
                      borderRadius: 10,
                      background: '#F7F5EF',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginBottom: 6,
                        gap: 8,
                        flexWrap: 'wrap',
                      }}
                    >
                      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                        <span className="badge badge-blue">
                          Q{q.question_number || idx + 1} • {q.question_type} ({q.marks}m)
                        </span>
                        <span className="badge badge-blue">Page {q.page_number || 1}</span>
                        {q.is_math && <span className="badge badge-amber">Math</span>}
                      </div>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button
                          className="btn btn-outline btn-sm"
                          onClick={() => setEditingQ({ ...q })}
                        >
                          Edit
                        </button>
                        <button
                          className="btn btn-danger btn-sm"
                          onClick={() => handleDeleteQuestion(q.id)}
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                    <div style={{ fontWeight: 600, marginBottom: 4 }}>{q.question_text}</div>
                    <div style={{ fontSize: '0.85rem', color: '#263B35' }}>
                      <strong>Answer:</strong> {q.correct_answer}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Edit Extracted Question Modal */}
      {editingQ && (
        <div className="modal-backdrop">
          <div className="modal-card wide">
            <h3 style={{ fontSize: '1.15rem', fontWeight: 700, color: '#1B2A26', marginBottom: 12 }}>
              Edit Extracted Question (Q{editingQ.question_number || editingQ.id})
            </h3>
            <form onSubmit={handleSaveEditQuestion} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div className="form-grid">
                <div className="form-group">
                  <label className="form-label">Question Number</label>
                  <input
                    className="input"
                    value={editingQ.question_number || ''}
                    onChange={(e) => setEditingQ({ ...editingQ, question_number: e.target.value })}
                  />
                </div>
                <div className="form-group">
                  <label className="form-label">Type</label>
                  <select
                    className="select"
                    value={editingQ.question_type}
                    onChange={(e) => setEditingQ({ ...editingQ, question_type: e.target.value })}
                  >
                    <option value="MCQ">MCQ</option>
                    <option value="fill_blank">fill_blank</option>
                    <option value="true_false">true_false</option>
                    <option value="1_mark">1_mark</option>
                    <option value="2_mark">2_mark</option>
                    <option value="3_mark">3_mark</option>
                    <option value="4_mark">4_mark</option>
                    <option value="5_mark">5_mark</option>
                    <option value="10_mark">10_mark</option>
                  </select>
                </div>
                <div className="form-group">
                  <label className="form-label">Marks</label>
                  <input
                    type="number"
                    className="input"
                    min={1}
                    max={10}
                    value={editingQ.marks}
                    onChange={(e) => setEditingQ({ ...editingQ, marks: e.target.value })}
                  />
                </div>
              </div>

              <div className="form-group">
                <label className="form-label">Question Text</label>
                <textarea
                  className="textarea"
                  value={editingQ.question_text}
                  onChange={(e) => setEditingQ({ ...editingQ, question_text: e.target.value })}
                  required
                />
              </div>

              <div className="form-group">
                <label className="form-label">Correct / Expected Answer</label>
                <textarea
                  className="textarea"
                  value={editingQ.correct_answer}
                  onChange={(e) => setEditingQ({ ...editingQ, correct_answer: e.target.value })}
                  required
                />
              </div>

              <div className="form-group">
                <label className="form-label">Marking Scheme</label>
                <input
                  className="input"
                  value={editingQ.marking_scheme || ''}
                  onChange={(e) => setEditingQ({ ...editingQ, marking_scheme: e.target.value })}
                />
              </div>

              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.88rem' }}>
                <input
                  type="checkbox"
                  checked={Boolean(editingQ.is_math)}
                  onChange={(e) => setEditingQ({ ...editingQ, is_math: e.target.checked })}
                />
                <span>Mathematical Question</span>
              </label>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-outline" onClick={() => setEditingQ(null)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save Question
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
