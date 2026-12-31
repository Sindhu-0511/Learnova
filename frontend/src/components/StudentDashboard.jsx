import { useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  GraduationCap,
  Landmark,
  Search,
  UserCheck,
} from 'lucide-react';
import { api } from '../api';

const BOARDS = [
  {
    id: 'Tamil Nadu State Board',
    title: 'Tamil Nadu State Board (Samacheer Kalvi)',
    desc: 'Exclusive TN SCERT curriculum for 10th, 11th & 12th standards — English & Tamil mediums.',
  },
];

const STANDARDS = [
  {
    id: '10th',
    title: '10th Standard',
    desc: 'Secondary board preparation — subjects load dynamically from imported official records.',
  },
  {
    id: '11th',
    title: '11th Standard',
    desc: 'Higher secondary Year 1 — subjects and textbook volumes load dynamically by stream.',
  },
  {
    id: '12th',
    title: '12th Standard',
    desc: 'Higher secondary Year 2 — complete board readiness with real imported volumes and papers.',
  },
];

const JOB_STATUS_LABEL = {
  Pending: 'Not Checked',
  Discovering: 'Searching',
  Downloading: 'Downloading',
  Processing: 'Processing',
  Completed: 'Imported',
  PartialSuccess: 'Partially Imported',
  NoResults: 'Requires Review',
  SourceUnavailable: 'Source Unavailable',
  Failed: 'Failed',
};

const TERMINAL_JOB_STATUSES = ['Completed', 'PartialSuccess', 'NoResults', 'SourceUnavailable', 'Failed'];

const SUBJECT_SUGGESTIONS = [
  'Mathematics',
  'Physics',
  'Chemistry',
  'Biology',
  'Bio-Chemistry',
  'Science',
  'Social Science',
  'Computer Science',
  'Computer Applications',
  'English',
  'Tamil',
  'Accountancy',
  'Economics',
  'Commerce',
  'Business Studies',
  'History',
  'Geography',
];

export default function StudentDashboard({
  selectedBoard,
  setSelectedBoard,
  selectedStandard,
  setSelectedStandard,
  selectedMedium,
  setSelectedMedium,
  selectedSubject,
  setSelectedSubject,
  student,
  setStudent,
  datasetVersion,
  onNavigate,
}) {
  const [syllabusData, setSyllabusData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const [name, setName] = useState(student?.name || '');
  const [email, setEmail] = useState(student?.email || '');
  const [rollNumber, setRollNumber] = useState(student?.roll_number || '');
  const [savingStudent, setSavingStudent] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');

  // Library Search
  const [searchTerm, setSearchTerm] = useState('');
  const [searchCategory, setSearchCategory] = useState('');
  const [searchResults, setSearchResults] = useState(null);
  const [searching, setSearching] = useState(false);

  // Live External Resource Discovery & Fetch
  const [discoverSubject, setDiscoverSubject] = useState('');
  const [discoverCategory, setDiscoverCategory] = useState('all');
  const [discoverJob, setDiscoverJob] = useState(null);
  const [discovering, setDiscovering] = useState(false);
  const discoverPollTicksRef = useRef({ jobId: null, ticks: 0 });

  const loadSyllabus = () => {
    setLoading(true);
    setError('');
    return api
      .getSyllabus(selectedBoard, selectedStandard, selectedMedium)
      .then((data) => {
        setSyllabusData(data);
      })
      .catch((err) => {
        setError(err.message);
      })
      .finally(() => {
        setLoading(false);
      });
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    api
      .getSyllabus(selectedBoard, selectedStandard, selectedMedium)
      .then((data) => {
        if (active) setSyllabusData(data);
      })
      .catch((err) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedBoard, selectedStandard, selectedMedium, datasetVersion]);

  const activeDiscoverJobId = discoverJob?.job_id ?? discoverJob?.id;
  useEffect(() => {
    if (!activeDiscoverJobId) return;
    if (TERMINAL_JOB_STATUSES.includes(discoverJob.status)) return;
    if (discoverPollTicksRef.current.jobId !== activeDiscoverJobId) {
      discoverPollTicksRef.current = { jobId: activeDiscoverJobId, ticks: 0 };
    }
    const MAX_POLL_TICKS = 60; // 60 * 2s = 2 minutes max
    const timer = setInterval(async () => {
      discoverPollTicksRef.current.ticks += 1;
      if (discoverPollTicksRef.current.ticks > MAX_POLL_TICKS) {
        clearInterval(timer);
        setDiscoverJob((prev) => (prev ? { ...prev, status: 'Failed', current_step: 'Timed out waiting for resource fetch job.' } : prev));
        setError(`Resource fetch job #${activeDiscoverJobId} timed out after 2 minutes. Please try again.`);
        return;
      }
      try {
        const latest = await api.getResourceJob(activeDiscoverJobId);
        setDiscoverJob({ ...latest, job_id: latest.id ?? activeDiscoverJobId });
        if (TERMINAL_JOB_STATUSES.includes(latest.status)) {
          clearInterval(timer);
          await loadSyllabus();
        }
      } catch (err) {
        clearInterval(timer);
        setError(err.message);
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [activeDiscoverJobId, discoverJob?.status]);

  const handleFetchOfficial = async (e) => {
    e.preventDefault();
    const subj = discoverSubject.trim();
    if (!subj) return;
    setDiscovering(true);
    setError('');
    setSavedMsg('');
    try {
      const { data } = await api.fetchOfficialResources({
        board: selectedBoard,
        standard: selectedStandard,
        medium: selectedMedium,
        subject: subj,
        category: discoverCategory,
        max_files: 3,
      });
      setDiscoverJob({ ...data, id: data.job_id });
      setSelectedSubject(subj);
    } catch (err) {
      setError(err.message);
    } finally {
      setDiscovering(false);
    }
  };

  const handleSaveStudent = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSavingStudent(true);
    setSavedMsg('');
    setError('');
    try {
      const created = await api.createStudent({
        name: name.trim(),
        board: selectedBoard,
        standard: selectedStandard,
        medium: selectedMedium,
        email: email.trim() || null,
        roll_number: rollNumber.trim() || null,
        preferred_subject: selectedSubject || null,
      });
      setStudent(created);
      setSavedMsg(
        `Profile saved for ${created.name} (${created.board} • ${created.standard} • ${created.medium}).`
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingStudent(false);
    }
  };

  const handleSearchLibrary = async (e) => {
    e.preventDefault();
    setSearching(true);
    setError('');
    try {
      const res = await api.searchLibrary(
        selectedBoard,
        selectedStandard,
        selectedMedium,
        searchTerm,
        searchCategory
      );
      setSearchResults(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setSearching(false);
    }
  };

  const syllabusSubjects = syllabusData?.subjects || [];
  const officialLinks = syllabusData?.official_links || [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
      {/* Cute Anime-Inspired Pastel Hero Banner */}
      <div
        className="card"
        style={{
          background: 'linear-gradient(125deg, #ede9fe 0%, #fce7f3 48%, #e0f2fe 100%)',
          color: '#1e1b4b',
          border: '1.5px solid #ddd6fe',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 20,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ flex: '1 1 360px' }}>
          <span
            className="badge"
            style={{ background: '#ffffff', color: '#6d28d9', border: '1px solid #ddd6fe', marginBottom: 10 }}
          >
            <GraduationCap size={14} /> Learnova AI • Classes 10, 11 & 12
          </span>
          <h1 style={{ fontSize: '1.72rem', fontWeight: 800, marginBottom: 6, color: '#312e81' }}>
            Learn Smarter. Shine Brighter. ✨
          </h1>
          <p style={{ color: '#4c1d95', maxWidth: 680, fontSize: '0.94rem', marginBottom: 12 }}>
            Explore official textbooks, verified book-back answers, 2024–2026 previous public papers, and smart mock tests tailored to your board, class, and medium.
          </p>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: '0.82rem' }}>
            <span className="badge" style={{ background: '#dcfce7', color: '#166534' }}>🎯 Daily Goal: 60 min focus</span>
            <span className="badge" style={{ background: '#fef3c7', color: '#92400e' }}>☕ Smart 10-min breaks</span>
            <span className="badge" style={{ background: '#e0f2fe', color: '#075985' }}>📚 {selectedBoard} • {selectedStandard} • {selectedMedium}</span>
          </div>
        </div>
        <svg width="132" height="122" viewBox="0 0 130 120" aria-hidden="true" className="anime-float" style={{ flexShrink: 0 }}>
          <circle cx="66" cy="60" r="50" fill="rgba(255,255,255,0.68)" />
          <path d="M18 30 L21 22 L24 30 L32 33 L24 36 L21 44 L18 36 L10 33 Z" fill="#fbbf24" />
          <path d="M108 24 L110 18 L112 24 L118 26 L112 28 L110 34 L108 28 L102 26 Z" fill="#ec4899" />
          <circle cx="106" cy="86" r="5" fill="#5eead4" />
          {/* Anime-inspired student mascot */}
          <path d="M38 52 C36 24, 96 24, 94 52 L98 84 C84 92, 48 92, 34 84 Z" fill="#4c1d95" />
          <ellipse cx="66" cy="54" rx="25" ry="22" fill="#fff1e6" />
          <path d="M41 48 C48 32, 63 30, 68 42 C72 30, 86 34, 90 48 C81 40, 72 41, 66 46 C59 41, 49 41, 41 48 Z" fill="#6d28d9" />
          <ellipse cx="50" cy="60" rx="5" ry="2.8" fill="#f9a8d4" opacity="0.75" />
          <ellipse cx="82" cy="60" rx="5" ry="2.8" fill="#f9a8d4" opacity="0.75" />
          <circle cx="56" cy="54" r="4" fill="#1e1b4b" />
          <circle cx="76" cy="54" r="4" fill="#1e1b4b" />
          <circle cx="57.4" cy="52.6" r="1.4" fill="#fff" />
          <circle cx="77.4" cy="52.6" r="1.4" fill="#fff" />
          <path d="M61 63 Q66 68 71 63" fill="none" stroke="#be185d" strokeWidth="2.4" strokeLinecap="round" />
          <circle cx="40" cy="52" r="5.5" fill="#f472b6" />
          <circle cx="92" cy="52" r="5.5" fill="#f472b6" />
          {/* Sweater & cute open book */}
          <path d="M44 82 Q66 74 88 82 L94 108 L38 108 Z" fill="#818cf8" />
          <path d="M58 80 L66 89 L74 80" fill="#fff" />
          <path d="M36 90 L66 96 L66 112 L36 106 Z" fill="#fef3c7" stroke="#f59e0b" strokeWidth="2" />
          <path d="M96 90 L66 96 L66 112 L96 106 Z" fill="#ffffff" stroke="#a78bfa" strokeWidth="2" />
        </svg>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {savedMsg && <div className="alert alert-success">{savedMsg}</div>}

      {/* Search Permanent Textbook Library */}
      <div className="card">
        <h2 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Search size={19} color="#2563eb" /> Search Textbook Library & Previous-Year Questions
        </h2>
        <p className="card-subtitle">
          Search across stored subjects, chapters, topics, textbook questions, and verified previous-year questions.
        </p>
        <form onSubmit={handleSearchLibrary} style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <input
            className="input"
            style={{ flex: '1 1 260px' }}
            placeholder="Search subjects, chapters, topics, or questions (e.g. Momentum, Quadratic, Matrices)..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
          />
          <select
            className="select"
            style={{ width: 200 }}
            value={searchCategory}
            onChange={(e) => setSearchCategory(e.target.value)}
          >
            <option value="">All Categories</option>
            <option value="textbook">Textbook Questions</option>
            <option value="exercise">Exercise Questions</option>
            <option value="important">Important Questions</option>
            <option value="previous_year">Previous-Year Questions</option>
            <option value="sample_paper">Sample / Model Paper Questions</option>
            <option value="ai_generated">AI-Generated Practice</option>
          </select>
          <button type="submit" className="btn btn-primary" disabled={searching}>
            <Search size={16} /> {searching ? 'Searching...' : 'Search'}
          </button>
        </form>

        {searchResults && (
          <div style={{ marginTop: 16 }}>
            <div style={{ fontSize: '0.86rem', color: '#475569', marginBottom: 10 }}>
              Found <strong>{searchResults.chapters.length}</strong> chapter(s) and{' '}
              <strong>{searchResults.questions.length}</strong> question(s) in{' '}
              {searchResults.board} {searchResults.standard}.
            </div>

            {searchResults.questions.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {searchResults.questions.slice(0, 8).map((q) => (
                  <div
                    key={q.id}
                    style={{
                      padding: 12,
                      border: '1px solid #dbe6f6',
                      borderRadius: 10,
                      background: '#f8fafc',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 12,
                      flexWrap: 'wrap',
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 4 }}>
                        <span className="badge badge-blue">{q.subject}</span>
                        <span className="badge badge-blue">
                          Ch {q.chapter_number}: {q.chapter_name}
                        </span>
                        <span className="badge badge-green">{q.marks} Mark(s)</span>
                        {q.exam_year && <span className="badge badge-amber">PYQ {q.exam_year}</span>}
                      </div>
                      <div style={{ fontWeight: 600, fontSize: '0.92rem' }}>{q.question_text}</div>
                    </div>
                    <button
                      className="btn btn-outline btn-sm"
                      onClick={() => {
                        setSelectedSubject(q.subject);
                        onNavigate('practice');
                      }}
                    >
                      Open in Practice
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Step 1: Medium Selection (Tamil Nadu State Board Exclusive) */}
      <div className="card" style={{ background: 'linear-gradient(120deg, #fff7ed 0%, #ffffff 55%, #f0fdfa 100%)', border: '1.5px solid #fed7aa' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 14 }}>
          <div>
            <div style={{ fontSize: '0.72rem', fontWeight: 800, color: '#c2410c', textTransform: 'uppercase', letterSpacing: '0.08em' }}>
              Exclusively Tamil Nadu State Board (Samacheer Kalvi)
            </div>
            <h2 className="card-title" style={{ marginTop: 4, marginBottom: 2 }}>1. Choose Your Medium of Instruction</h2>
            <p className="card-subtitle" style={{ marginBottom: 0 }}>
              Part-I Tamil &amp; Part-II English are available in both mediums; core subjects strictly follow your chosen medium.
            </p>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            {['English', 'Tamil'].map((med) => (
              <button
                key={med}
                type="button"
                className={`btn btn-sm ${selectedMedium === med ? 'btn-primary' : 'btn-outline'}`}
                style={selectedMedium === med ? { background: med === 'Tamil' ? '#0f766e' : '#6d28d9', borderColor: 'transparent', padding: '10px 18px', borderRadius: 12 } : { padding: '10px 18px', borderRadius: 12, background: '#fff' }}
                onClick={() => {
                  setSelectedMedium(med);
                  setSelectedSubject('');
                }}
              >
                {med === 'Tamil' ? 'தமிழ் Medium' : 'English Medium'}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Step 2: Select Standard */}
      <div>
        <h2 className="card-title">2. Select Your Standard</h2>
        <p className="card-subtitle">
          Only 10th, 11th, and 12th standard students are permitted on this platform.
        </p>
        <div className="grid-3">
          {STANDARDS.map((std) => {
            const isSelected = selectedStandard === std.id;
            return (
              <button
                key={std.id}
                className={`standard-card ${isSelected ? 'selected' : ''}`}
                onClick={() => {
                  setSelectedStandard(std.id);
                  setSelectedSubject('');
                }}
              >
                <div className="standard-badge">
                  {isSelected ? <CheckCircle2 size={14} /> : <GraduationCap size={14} />}
                  {std.id} Standard
                </div>
                <div style={{ fontSize: '1.15rem', fontWeight: 700, color: '#0b2545', marginBottom: 6 }}>
                  {std.title}
                </div>
                <p style={{ fontSize: '0.86rem', color: '#475569' }}>{std.desc}</p>
              </button>
            );
          })}
        </div>
      </div>

      {/* Step 3: Dynamic Source-Traceable Syllabus & Subjects */}
      <div className="card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <h2 className="card-title">
              3. Dynamic Official Resources ({selectedBoard} • {selectedStandard} • {selectedMedium})
            </h2>
            <p className="card-subtitle" style={{ marginBottom: 12 }}>
              Subjects, chapters, and counts come strictly from verified imported records and official
              discovery results — no hardcoded syllabus arrays.
            </p>
          </div>
          {loading && <span className="badge badge-blue">Checking database...</span>}
        </div>

        {/* Live Official Resource Discovery & Fetch Form */}
        <form
          onSubmit={handleFetchOfficial}
          style={{
            display: 'flex',
            gap: 10,
            flexWrap: 'wrap',
            alignItems: 'center',
            padding: 12,
            borderRadius: 10,
            background: '#f8fafc',
            border: '1px solid #dbe6f6',
            marginBottom: 16,
          }}
        >
          <input
            className="input"
            list="smartlearn-subject-list"
            style={{ flex: '1 1 200px' }}
            placeholder="Subject to discover (e.g. Physics, Chemistry, Mathematics)"
            value={discoverSubject}
            onChange={(e) => setDiscoverSubject(e.target.value)}
            required
          />
          <datalist id="smartlearn-subject-list">
            {SUBJECT_SUGGESTIONS.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
          <select
            className="select"
            style={{ width: 190 }}
            value={discoverCategory}
            onChange={(e) => setDiscoverCategory(e.target.value)}
          >
            <option value="all">All Official Resources</option>
            <option value="textbook">Textbooks Only</option>
            <option value="previous_year">Previous-Year Papers</option>
            <option value="sample_paper">Sample Papers</option>
            <option value="syllabus">Syllabus</option>
          </select>
          <button type="submit" className="btn btn-primary btn-sm" disabled={discovering}>
            {discovering ? 'Queuing...' : 'Discover & Fetch Official Resources'}
          </button>
        </form>

        {discoverJob && (
          <div
            className={`alert ${
              discoverJob.status === 'SourceUnavailable' || discoverJob.status === 'Failed'
                ? 'alert-error'
                : 'alert-info'
            }`}
            style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6, marginBottom: 14 }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <strong>Live Resource Fetch Job #{discoverJob.job_id || discoverJob.id}</strong>
              <span
                className={`badge ${
                  discoverJob.status === 'Completed'
                    ? 'badge-green'
                    : discoverJob.status === 'PartialSuccess' || discoverJob.status === 'NoResults'
                    ? 'badge-amber'
                    : discoverJob.status === 'Failed' || discoverJob.status === 'SourceUnavailable'
                    ? 'badge-red'
                    : 'badge-blue'
                }`}
              >
                {JOB_STATUS_LABEL[discoverJob.status] || discoverJob.status} • {discoverJob.progress_percent || 0}%
              </span>
            </div>
            <div style={{ fontSize: '0.84rem' }}>{discoverJob.current_step}</div>
            {discoverJob.result_summary?.failed_domains?.length > 0 && (
              <div style={{ fontSize: '0.8rem' }}>
                Unavailable official source(s): <strong>{discoverJob.result_summary.failed_domains.join(', ')}</strong>
              </div>
            )}
            {discoverJob.result_summary?.truncated_docs?.length > 0 && (
              <div style={{ fontSize: '0.8rem', color: '#92400e', background: '#fef3c7', padding: '6px 10px', borderRadius: 6 }}>
                Large textbook notice:{' '}
                {discoverJob.result_summary.truncated_docs
                  .map((d) => `${d.filename} (parsed ${d.pages_parsed}/${d.total_pages} pages)`)
                  .join('; ')}
              </div>
            )}
            {!TERMINAL_JOB_STATUSES.includes(discoverJob.status) && (
              <div style={{ height: 6, background: '#dbeafe', borderRadius: 99, overflow: 'hidden' }}>
                <div style={{ width: `${Math.max(5, discoverJob.progress_percent || 5)}%`, height: '100%', background: '#2563eb' }} />
              </div>
            )}
          </div>
        )}

        {syllabusSubjects.length === 0 ? (
          <div className="alert alert-info">
            No subjects have been imported or discovered yet for{' '}
            <strong>{selectedBoard} • {selectedStandard} • {selectedMedium}</strong>. Use the
            <strong> Discover & Fetch Official Resources</strong> bar above to pull real textbooks,
            syllabus, and question papers directly from official board portals.
          </div>
        ) : (
          <div className="grid-3">
            {syllabusSubjects.map((item) => {
              const hasImported = item.chapter_count > 0 || item.question_count > 0 || item.syllabus_count > 0 || item.textbook_count > 0;
              const isActive = selectedSubject === item.subject;
              const statusLabel = hasImported
                ? item.question_count > 0
                  ? 'Imported'
                  : 'Partially Imported'
                : item.discovered_external_count > 0
                ? 'Sources Found'
                : 'Not Checked';

              return (
                <div
                  key={item.subject}
                  className="subject-card"
                  style={
                    isActive
                      ? { borderColor: '#2563eb', background: '#eff6ff', borderWidth: 2 }
                      : undefined
                  }
                >
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                      <strong style={{ fontSize: '1.02rem', color: '#0b2545' }}>{item.subject}</strong>
                      <span className={`badge ${item.question_count > 0 ? 'badge-green' : hasImported ? 'badge-blue' : 'badge-amber'}`}>
                        {statusLabel}
                      </span>
                    </div>
                    <div style={{ fontSize: '0.8rem', color: '#475569', marginTop: 6, lineHeight: 1.5 }}>
                      <div>Syllabus: <strong>{item.syllabus_count || 0}</strong> • Textbooks: <strong>{item.textbook_count || 0}</strong> • Chapters: <strong>{item.chapter_count}</strong></div>
                      <div>Textbook Qs: <strong>{item.textbook_question_count || 0}</strong> • PYQ Papers: <strong>{item.pyq_paper_count || 0}</strong> • PYQ Qs: <strong>{item.pyq_count || 0}</strong></div>
                      <div>Sample Qs: <strong>{item.sample_question_count || 0}</strong>{item.ai_question_count > 0 ? <> • AI Qs: <strong>{item.ai_question_count}</strong></> : null}</div>
                      {item.source_domains?.length > 0 && (
                        <div style={{ fontSize: '0.74rem', color: '#1d4ed8', marginTop: 2 }}>
                          Source: {item.source_domains.slice(0, 2).join(', ')}
                        </div>
                      )}
                      {item.last_checked_at && (
                        <div style={{ fontSize: '0.72rem', color: '#64748b' }}>
                          Last checked: {new Date(item.last_checked_at).toLocaleString()}
                        </div>
                      )}
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      className="btn btn-primary btn-sm"
                      disabled={item.chapter_count === 0 && item.question_count === 0}
                      onClick={() => {
                        setSelectedSubject(item.subject);
                        onNavigate('practice');
                      }}
                    >
                      <BookOpen size={14} /> {item.chapter_count > 0 || item.question_count > 0 ? 'Practice' : 'No Data Yet'}
                    </button>
                    <button
                      className="btn btn-outline btn-sm"
                      disabled={item.question_count === 0}
                      onClick={() => {
                        setSelectedSubject(item.subject);
                        onNavigate('mock-test');
                      }}
                    >
                      <ClipboardCheck size={14} /> {item.question_count > 0 ? 'Mock Test' : 'No Qs Yet'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {officialLinks.length > 0 && (
          <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid #dbe6f6' }}>
            <div className="form-label" style={{ marginBottom: 6 }}>
              Verified Official &amp; Guide Resource Links (Tamil Nadu State Board {selectedStandard})
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              {officialLinks.slice(0, 5).map((lk, idx) => (
                <a
                  key={idx}
                  href={lk.source_url}
                  target="_blank"
                  rel="noreferrer"
                  className="btn btn-outline btn-sm"
                  style={{ textDecoration: 'none', maxWidth: 320, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', display: 'inline-block' }}
                  title={`${lk.title} (${lk.source_domain})`}
                >
                  {lk.title} ({lk.source_domain})
                </a>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Student Profile Sync Card */}
      <div className="card">
        <h2 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <UserCheck size={20} color="#2563eb" /> Student Profile (10th / 11th / 12th)
        </h2>
        {student ? (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, marginTop: 8 }}>
            <div style={{ fontSize: '0.92rem', color: '#334155' }}>
              Signed in as <strong>{student.name}</strong> ({student.email || 'no email'}) —{' '}
              <strong>{student.board}</strong> • <strong>{student.standard}</strong> • {student.medium} Medium
              {student.academic_group ? ` • ${student.academic_group}` : ''}
            </div>
            <button type="button" className="btn btn-primary btn-sm" onClick={() => onNavigate?.('profile')}>
              Edit in My Profile <ArrowRight size={14} />
            </button>
          </div>
        ) : (
        <>
        <p className="card-subtitle">
          Save your student details so your mock test results and performance history are saved.
        </p>
        <form onSubmit={handleSaveStudent} className="form-grid">
          <div className="form-group">
            <label className="form-label">Student Full Name *</label>
            <input
              className="input"
              placeholder="e.g. Aarav Patel"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>
          <div className="form-group">
            <label className="form-label">Board</label>
            <select
              className="select"
              value="Tamil Nadu State Board"
              disabled
            >
              <option value="Tamil Nadu State Board">Tamil Nadu State Board</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">Standard (10th–12th only)</label>
            <select
              className="select"
              value={selectedStandard}
              onChange={(e) => setSelectedStandard(e.target.value)}
            >
              <option value="10th">10th Standard</option>
              <option value="11th">11th Standard</option>
              <option value="12th">12th Standard</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">Roll Number (Optional)</label>
            <input
              className="input"
              placeholder="e.g. 12A-042"
              value={rollNumber}
              onChange={(e) => setRollNumber(e.target.value)}
            />
          </div>
          <div className="form-group">
            <label className="form-label">Email (Optional)</label>
            <input
              className="input"
              type="email"
              placeholder="student@school.edu"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="form-group" style={{ justifyContent: 'flex-end' }}>
            <button className="btn btn-primary" type="submit" disabled={savingStudent}>
              {savingStudent ? 'Saving...' : 'Save Student Profile'}
              <ArrowRight size={16} />
            </button>
          </div>
        </form>
        </>
        )}
      </div>
    </div>
  );
}
