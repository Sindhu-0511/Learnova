import { useEffect, useRef, useState } from 'react';
import {
  ArrowRight,
  Award,
  BookOpen,
  CheckCircle2,
  ClipboardCheck,
  GraduationCap,
  Landmark,
  Search,
  Sparkles,
  UserCheck,
} from 'lucide-react';
import { api } from '../api';
import { getSubjectBookTheme } from './SubjectBookTheme';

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

  // Real aggregated progress stats from loaded syllabusData (zero dummy data)
  const totalChaptersLoaded = syllabusSubjects.reduce((acc, s) => acc + (s.chapter_count || 0), 0);
  const totalQuestionsLoaded = syllabusSubjects.reduce((acc, s) => acc + (s.question_count || 0), 0);
  const totalPyqPapersLoaded = syllabusSubjects.reduce((acc, s) => acc + (s.pyq_paper_count || 0), 0);
  const readySubjectsCount = syllabusSubjects.filter((s) => (s.question_count || 0) > 0).length;
  const readyPct = syllabusSubjects.length ? Math.round((readySubjectsCount / syllabusSubjects.length) * 100) : 0;

  return (
    <div className="ln-page-enter" style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
      {/* Editorial Reading-Room Banner: solid deep olive #263B35 + warm ivory + 3D stacked books */}
      <div className="ln-home-hero ln-3d-stage">
        <div style={{ position: 'relative', zIndex: 2 }}>
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 7,
              background: 'rgba(247,245,239,0.12)',
              color: '#E2C59B',
              border: '1px solid rgba(212,185,153,0.42)',
              borderRadius: 4,
              padding: '4px 12px',
              fontSize: '0.72rem',
              fontWeight: 700,
              letterSpacing: '0.09em',
              textTransform: 'uppercase',
              marginBottom: 14,
            }}
          >
            <GraduationCap size={14} /> {selectedBoard} • {selectedStandard} • {selectedMedium}
          </span>
          <h1 className="ln-serif" style={{ fontSize: '2.15rem', fontWeight: 600, lineHeight: 1.15, marginBottom: 10, color: '#F7F5EF' }}>
            {student?.name ? `Welcome back, ${student.name}.` : 'Your Digital Academic Library.'}
          </h1>
          <p style={{ color: '#E1DDD2', maxWidth: 540, fontSize: '0.96rem', marginBottom: 20, lineHeight: 1.6 }}>
            Curated Samacheer Kalvi cloth-bound volumes, verified chapter exercises, public examination archives, and distraction-free timed assessments.
          </p>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
            <button
              className="btn"
              style={{ background: '#F7F5EF', color: '#263B35', fontWeight: 700, borderRadius: 8, padding: '10px 20px', border: '1px solid #D4B999' }}
              onClick={() => onNavigate('library')}
            >
              <BookOpen size={16} /> Browse 3D Library
            </button>
            <button
              className="btn"
              style={{ background: 'transparent', color: '#F7F5EF', border: '1px solid rgba(212,185,153,0.52)', borderRadius: 8, padding: '10px 18px', fontWeight: 600 }}
              onClick={() => onNavigate('practice')}
            >
              <Sparkles size={16} /> Chapter Practice
            </button>
          </div>
        </div>

        {/* Floating 3D-inspired stacked hardcover books & brass accents */}
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 14, position: 'relative', zIndex: 2 }}>
          <svg width="210" height="140" viewBox="0 0 210 140" aria-hidden="true" style={{ overflow: 'visible' }}>
            <defs>
              <linearGradient id="lnBookTop" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor="#A77B50" />
                <stop offset="100%" stopColor="#7A5833" />
              </linearGradient>
              <linearGradient id="lnCapGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor="#6B2737" />
                <stop offset="100%" stopColor="#4A1A25" />
              </linearGradient>
            </defs>
            {/* Floating 3D stacked cloth-bound books */}
            <g className="ln-float-slow">
              <ellipse cx="105" cy="116" rx="58" ry="11" fill="rgba(15,23,18,0.34)" />
              <path d="M52 78 L105 58 L158 78 L105 98 Z" fill="#F7F5EF" />
              <path d="M52 78 L105 98 L105 110 L52 90 Z" fill="#263B35" />
              <path d="M158 78 L105 98 L105 110 L158 90 Z" fill="#E8E3D8" />
              <path d="M60 66 L105 49 L150 66 L105 83 Z" fill="url(#lnBookTop)" />
              <path d="M60 66 L105 83 L105 91 L60 74 Z" fill="#5B3F25" />
              <path d="M150 66 L105 83 L105 91 L150 74 Z" fill="#F2EBE0" />
            </g>
            {/* Subtle academic cap */}
            <g className="ln-float-alt">
              <polygon points="105,14 148,29 105,44 62,29" fill="url(#lnCapGrad)" stroke="#D4B999" strokeWidth="1.2" />
              <path d="M82 36 L82 48 Q105 58 128 48 L128 36" fill="#2B1419" />
              <line x1="146" y1="30" x2="152" y2="50" stroke="#D4B999" strokeWidth="2.2" strokeLinecap="round" />
              <circle cx="152" cy="52" r="3.5" fill="#D4B999" />
            </g>
            {/* Brass medallion seals */}
            <g className="ln-float-slow">
              <circle cx="34" cy="54" r="17" fill="rgba(232,227,216,0.12)" stroke="#A77B50" strokeWidth="1.2" />
              <ellipse cx="34" cy="54" rx="11" ry="4.5" fill="none" stroke="#D4B999" strokeWidth="1.4" transform="rotate(35 34 54)" />
              <ellipse cx="34" cy="54" rx="11" ry="4.5" fill="none" stroke="#E8E3D8" strokeWidth="1.4" transform="rotate(-35 34 54)" />
              <circle cx="34" cy="54" r="2.5" fill="#D4B999" />
            </g>
            <g className="ln-float-alt">
              <circle cx="176" cy="60" r="16" fill="rgba(166,93,69,0.22)" stroke="#D4B999" strokeWidth="1.2" />
              <text x="176" y="65" textAnchor="middle" fontSize="14" fill="#F7F5EF" fontFamily="Georgia, serif">§</text>
            </g>
          </svg>
          <div
            style={{
              background: 'rgba(247,245,239,0.10)',
              border: '1px solid rgba(212,185,153,0.34)',
              borderRadius: 12,
              padding: '10px 16px',
              display: 'flex',
              alignItems: 'center',
              gap: 14,
              fontSize: '0.8rem',
            }}
          >
            <svg width="46" height="46" viewBox="0 0 46 46">
              <circle cx="23" cy="23" r="18" fill="none" stroke="rgba(232,227,216,0.22)" strokeWidth="4.5" />
              <circle
                cx="23"
                cy="23"
                r="18"
                fill="none"
                stroke="#D4B999"
                strokeWidth="4.5"
                strokeLinecap="round"
                strokeDasharray={`${(readyPct / 100) * 113.1} 113.1`}
                transform="rotate(-90 23 23)"
              />
              <text x="23" y="27" textAnchor="middle" fontSize="11" fontWeight="700" fill="#F7F5EF">{readyPct}%</text>
            </svg>
            <div>
              <div style={{ fontWeight: 700, color: '#F7F5EF' }}>
                {readySubjectsCount}/{syllabusSubjects.length || 0} Subjects Ready
              </div>
              <div style={{ color: '#D4C8B4', fontSize: '0.74rem' }}>
                {totalChaptersLoaded} chapters • {totalQuestionsLoaded.toLocaleString()} Qs • {totalPyqPapersLoaded} PYQs
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Quick-Access Academic Shortcut Tiles */}
      <div className="ln-home-shortcuts ln-3d-stage">
        <button
          type="button"
          className="ln-shortcut-tile"
          style={{ background: 'linear-gradient(145deg, #5C3D2E 0%, #7A523B 100%)' }}
          onClick={() => onNavigate('library')}
        >
          <div className="ln-shortcut-icon"><BookOpen size={20} /></div>
          <div style={{ fontWeight: 700, fontSize: '1rem' }}>3D Subject Library</div>
          <div style={{ fontSize: '0.77rem', color: '#ECE3D8' }}>Official Samacheer Kalvi volumes</div>
        </button>
        <button
          type="button"
          className="ln-shortcut-tile"
          style={{ background: 'linear-gradient(145deg, #263B35 0%, #37534B 100%)' }}
          onClick={() => onNavigate('practice')}
        >
          <div className="ln-shortcut-icon"><Sparkles size={20} /></div>
          <div style={{ fontWeight: 700, fontSize: '1rem' }}>Chapter Practice</div>
          <div style={{ fontSize: '0.77rem', color: '#DFE7E2' }}>Verified answers &amp; excerpts</div>
        </button>
        <button
          type="button"
          className="ln-shortcut-tile"
          style={{ background: 'linear-gradient(145deg, #854534 0%, #A65D45 100%)' }}
          onClick={() => onNavigate('mock-test')}
        >
          <div className="ln-shortcut-icon"><ClipboardCheck size={20} /></div>
          <div style={{ fontWeight: 700, fontSize: '1rem' }}>Online Mock Test</div>
          <div style={{ fontSize: '0.77rem', color: '#F3E5DE' }}>Timed exam &amp; instant grading</div>
        </button>
        <button
          type="button"
          className="ln-shortcut-tile"
          style={{ background: 'linear-gradient(145deg, #7A5833 0%, #A77B50 100%)' }}
          onClick={() => onNavigate('results')}
        >
          <div className="ln-shortcut-icon"><Award size={20} /></div>
          <div style={{ fontWeight: 700, fontSize: '1rem' }}>Results &amp; Progress</div>
          <div style={{ fontSize: '0.77rem', color: '#F4EDE2' }}>Score charts &amp; topic mastery</div>
        </button>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {savedMsg && <div className="alert alert-success">{savedMsg}</div>}

      {/* Search Permanent Textbook Library */}
      <div className="card">
        <h2 className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Search size={19} color="#263B35" /> Search Textbook Library & Previous-Year Questions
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
            <div style={{ fontSize: '0.86rem', color: '#68665F', marginBottom: 10 }}>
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
                      border: '1px solid #E1DDD2',
                      borderRadius: 10,
                      background: '#F7F5EF',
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
      <div className="card" style={{ background: '#EEEAE0', border: '1px solid #E1DDD2' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 14 }}>
          <div>
            <div style={{ fontSize: '0.72rem', fontWeight: 700, color: '#A65D45', textTransform: 'uppercase', letterSpacing: '0.08em' }}>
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
                style={selectedMedium === med ? { background: med === 'Tamil' ? '#6B2737' : '#263B35', borderColor: 'transparent', padding: '10px 18px', borderRadius: 10 } : { padding: '10px 18px', borderRadius: 10, background: '#FFFFFF' }}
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
                <div style={{ fontSize: '1.15rem', fontWeight: 700, color: '#1B2A26', marginBottom: 6 }}>
                  {std.title}
                </div>
                <p style={{ fontSize: '0.86rem', color: '#68665F' }}>{std.desc}</p>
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
            background: '#F7F5EF',
            border: '1px solid #E1DDD2',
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
              <div style={{ fontSize: '0.8rem', color: '#92400e', background: '#F2EBE0', padding: '6px 10px', borderRadius: 6 }}>
                Large textbook notice:{' '}
                {discoverJob.result_summary.truncated_docs
                  .map((d) => `${d.filename} (parsed ${d.pages_parsed}/${d.total_pages} pages)`)
                  .join('; ')}
              </div>
            )}
            {!TERMINAL_JOB_STATUSES.includes(discoverJob.status) && (
              <div style={{ height: 6, background: '#E8E3D8', borderRadius: 99, overflow: 'hidden' }}>
                <div style={{ width: `${Math.max(5, discoverJob.progress_percent || 5)}%`, height: '100%', background: '#263B35' }} />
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
          <div className="ln-bookshelf-wood">
            {syllabusSubjects.map((item, idx) => {
              const hasImported = item.chapter_count > 0 || item.question_count > 0 || item.syllabus_count > 0 || item.textbook_count > 0;
              const isActive = selectedSubject === item.subject;
              const theme = getSubjectBookTheme(item.subject, idx);
              const depthPx = item.question_count >= 250 ? 18 : item.question_count >= 120 ? 14 : item.chapter_count >= 5 ? 11 : 8;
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
                  className="ln-3d-book"
                  style={{ '--book-depth': `${depthPx}px`, ...(isActive ? { outline: '2px solid #A77B50', outlineOffset: 3 } : {}) }}
                >
                  <div className="ln-3d-book-cover" style={{ background: theme.cover, minHeight: 132 }}>
                    <div className="ln-book-foil-frame" aria-hidden="true" />
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, position: 'relative', zIndex: 1 }}>
                      <span style={{ fontSize: '0.67rem', fontWeight: 700, padding: '2px 8px', borderRadius: 3, border: '1px solid rgba(212,185,153,0.45)', color: '#F2EBE0', letterSpacing: '0.04em' }}>
                        {statusLabel}
                      </span>
                      <span style={{ fontSize: '0.7rem', fontWeight: 600, color: '#E1DDD2' }}>
                        {item.chapter_count} Ch • {item.question_count} Qs
                      </span>
                    </div>
                    <div style={{ position: 'relative', zIndex: 1 }}>
                      <div className="ln-book-title-serif" style={{ fontSize: '1.24rem', lineHeight: 1.18, color: '#F7F5EF' }}>{item.subject}</div>
                      <div style={{ fontSize: '0.73rem', color: '#E8E3D8', marginTop: 3 }}>{theme.tagline}</div>
                    </div>
                    <span className="ln-book-emblem" aria-hidden="true">{theme.emblem}</span>
                    <span className="ln-book-ribbon" aria-hidden="true" style={{ background: theme.spine === '#3F151F' ? '#A77B50' : '#A65D45' }} />
                  </div>
                  <div style={{ padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div style={{ fontSize: '0.78rem', color: '#68665F', lineHeight: 1.48 }}>
                      <div>Syllabus: <strong>{item.syllabus_count || 0}</strong> • Textbooks: <strong>{item.textbook_count || 0}</strong> • PYQ Papers: <strong>{item.pyq_paper_count || 0}</strong></div>
                      <div>Textbook Qs: <strong>{item.textbook_question_count || 0}</strong> • PYQ Qs: <strong>{item.pyq_count || 0}</strong>{item.ai_question_count > 0 ? <> • AI: <strong>{item.ai_question_count}</strong></> : null}</div>
                      {item.source_domains?.length > 0 && (
                        <div style={{ fontSize: '0.72rem', color: theme.ink, fontWeight: 600, marginTop: 2 }}>
                          Source: {item.source_domains.slice(0, 2).join(', ')}
                        </div>
                      )}
                      {item.last_checked_at && (
                        <div style={{ fontSize: '0.7rem', color: '#68665F' }}>
                          Last checked: {new Date(item.last_checked_at).toLocaleString()}
                        </div>
                      )}
                    </div>

                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                      <button
                        className="btn btn-primary btn-sm"
                        style={{ background: theme.cover }}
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
                </div>
              );
            })}
          </div>
        )}

        {officialLinks.length > 0 && (
          <div style={{ marginTop: 16, paddingTop: 14, borderTop: '1px solid #E1DDD2' }}>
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
          <UserCheck size={20} color="#263B35" /> Student Profile (10th / 11th / 12th)
        </h2>
        {student ? (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12, marginTop: 8 }}>
            <div style={{ fontSize: '0.92rem', color: '#292B29' }}>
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
